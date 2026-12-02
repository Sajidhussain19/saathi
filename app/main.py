"""Saathi API: technician voice app, supervisor console, and the Live WebSocket."""
import asyncio
import hmac
import json
import logging
import os
from collections import defaultdict
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .agent.gemini import embed
from .agent.tools import approve_captured
from .core.config import get_settings
from .core.events import bus
from .core.metrics import metrics
from .integrations.cmms import get_cmms
from .live.bridge import LiveBridge
from .retrieval.search import HybridIndex

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(levelname)s %(name)s %(message)s")
log = logging.getLogger("saathi")

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"
settings = get_settings()
os.chdir(ROOT)   # corpus/index paths are relative to the repo root

index = HybridIndex(settings.corpus_dir, settings.index_path, embedder=embed if settings.gcp_project else None, embed_timeout_s=settings.embed_timeout_s)
app = FastAPI(title="Saathi", version="0.1.0")
app.mount("/static", StaticFiles(directory=WEB), name="static")

_active: dict[str, int] = defaultdict(int)
_bg: set = set()   # keep references to background tasks so they are not garbage-collected


async def _warm_up() -> None:
    """One tiny embedding + grounding call so the first real question after a cold start
    does not hit the grounding timeout (measured: ~5.6 s first call vs ~1.5 s warm)."""
    from .agent.gemini import compose_grounded_answer
    try:
        hits = await asyncio.to_thread(index.search, "compressor overheating", 2)
        await compose_grounded_answer("compressor overheating", "", "en-IN", hits)
        log.info("warm-up done")
    except Exception as e:  # never block or crash startup
        log.warning("warm-up failed: %s", e)


@app.on_event("startup")
async def _startup() -> None:
    if get_settings().gcp_project:
        asyncio.create_task(_warm_up())


def _client_ip(scope_headers, fallback: str) -> str:
    fwd = dict(scope_headers).get(b"x-forwarded-for", b"").decode()
    return fwd.split(",")[0].strip() or fallback


@app.get("/")
async def technician_app():
    return FileResponse(WEB / "index.html")


@app.get("/console")
async def console():
    return FileResponse(WEB / "console.html")


@app.get("/manifest.webmanifest")
async def manifest():
    return FileResponse(WEB / "manifest.webmanifest", media_type="application/manifest+json")


@app.get("/api/health")
async def health():
    cmms = await get_cmms().health()
    return {"ok": True, "chunks": len(index.chunks), "dense": index.vectors is not None,
            "gemini": bool(settings.gcp_project), "live_model": settings.live_model, "cmms": cmms}


@app.get("/api/metrics")
async def get_metrics():
    return metrics.summary()


EXPORT_COLUMNS = ("ts", "time_utc", "session", "label", "latency_ms", "noise_db")


@app.get("/api/metrics/export")
async def export_metrics(format: str = Query("json", pattern="^(json|csv)$"), label: str | None = None):
    """Per-turn measurements (browser end-of-speech -> first audio). Since the last restart only;
    for older data use Cloud Logging (docs/RESULTS.md)."""
    import csv
    import io
    import time as _t
    rows = [{**r, "time_utc": _t.strftime("%Y-%m-%dT%H:%M:%SZ", _t.gmtime(r["ts"]))}
            for r in metrics.export_rows(label)]
    if format == "csv":
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=EXPORT_COLUMNS, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
        return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
                                 headers={"Content-Disposition": "attachment; filename=saathi-turns.csv"})
    return {"source": "in-memory since last restart", "count": len(rows), "rows": rows}


@app.get("/api/events")
async def events(request: Request):
    """Server-Sent Events stream for the supervisor console (history first, then live)."""
    q = bus.subscribe()

    async def stream():
        try:
            for e in bus.history():
                yield f"data: {json.dumps(e, default=str, ensure_ascii=False)}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    e = await asyncio.wait_for(q.get(), timeout=15)
                    yield f"data: {json.dumps(e, default=str, ensure_ascii=False)}\n\n"
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
        finally:
            bus.unsubscribe(q)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/api/search")
async def search(q: str = Query(..., min_length=2, max_length=300), machine: str | None = None):
    hits = index.search(q, k=settings.top_k, machine=machine)
    return [{"cite": h.chunk.cite, "title": h.chunk.title, "id": h.chunk.id, "score": round(h.score, 4),
             "bm25_rank": h.bm25_rank, "dense_rank": h.dense_rank} for h in hits]


@app.get("/api/knowledge")
async def captured():
    p = Path(settings.corpus_dir) / "captured.jsonl"
    if not p.exists():
        return []
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]


@app.post("/api/knowledge/{entry_id}/approve")
async def approve(entry_id: str, x_console_token: str | None = Header(default=None)):
    token = os.getenv("CONSOLE_TOKEN")
    if token and not hmac.compare_digest((x_console_token or "").encode(), token.encode()):
        raise HTTPException(401, "console token required")
    if not approve_captured(settings.corpus_dir, entry_id):
        raise HTTPException(404, "not found")
    index.reload()   # BM25 picks it up immediately; dense vectors on next build_index run
    bus.publish("knowledge_approved", None, id=entry_id)
    return {"ok": True}


@app.websocket("/ws/live")
async def live(ws: WebSocket):
    ip = _client_ip(ws.scope.get("headers", []), ws.client.host if ws.client else "?")
    if _active[ip] >= settings.max_sessions_per_ip:
        await ws.close(code=4429, reason="Too many sessions from this device")
        return
    await ws.accept()
    _active[ip] += 1
    try:
        if not settings.gcp_project:
            await ws.send_text(json.dumps({"type": "error", "message": "Server is missing GCP_PROJECT."}))
            return
        # Re-warm per session: after an idle gap the startup warm-up has gone cold and the
        # first grounding call timed out (seen 30 Nov: 4.9 s tool call, 40 min after startup).
        _bg.add(t := asyncio.create_task(_warm_up()))
        t.add_done_callback(_bg.discard)
        await LiveBridge(ws, index).run()
    except WebSocketDisconnect:
        pass
    finally:
        _active[ip] -= 1
        try:
            await ws.close()
        except Exception:
            pass


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    log.exception("unhandled error")
    return JSONResponse({"ok": False, "error": "internal error"}, status_code=500)
