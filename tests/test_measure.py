"""Measurement tooling: labels, per-turn export, latency report (judge feedback #2 and #3)."""
import asyncio
import json

from fastapi.testclient import TestClient

from app.core.metrics import GlobalMetrics, clean_label


def test_labels_are_whitelisted():
    assert clean_label("70dB") == "70dB" and clean_label("study") == "study"
    assert clean_label("<script>") == "" and clean_label(None) == ""


def test_bridge_records_labelled_turns(monkeypatch):
    import app.live.bridge as bridge
    from app.core.config import get_settings
    from app.retrieval.search import HybridIndex

    fresh = GlobalMetrics()
    monkeypatch.setattr(bridge, "metrics", fresh)
    events = []
    monkeypatch.setattr(bridge.bus, "publish", lambda kind, sid, **kw: events.append((kind, kw)))

    class WS:
        def __init__(self, msgs):
            self.msgs = msgs

        async def receive(self):
            return self.msgs.pop(0)

    msgs = [{"type": "websocket.receive", "text": json.dumps({"type": "latency", "ms": 1850, "noise_db": -48.2})},
            {"type": "websocket.receive", "text": json.dumps({"type": "latency", "ms": 5})},   # ignored: < 50 ms
            {"type": "websocket.disconnect"}]
    b = bridge.LiveBridge(WS(msgs), HybridIndex(get_settings().corpus_dir, None))
    b.label = "70dB"
    try:
        asyncio.run(b._browser_to_gemini(session=None))
    except Exception:
        pass   # WebSocketDisconnect ends the uplink
    rows = fresh.export_rows()
    assert len(rows) == 1 and rows[0]["label"] == "70dB" and rows[0]["latency_ms"] == 1850.0
    assert rows[0]["noise_db"] == -48.2 and rows[0]["session"] == b.sid
    logged = [kw for kind, kw in events if kind == "latency"]
    assert logged and logged[0]["label"] == "70dB"   # durable copy in Cloud Logging


def test_export_endpoint_json_and_csv(monkeypatch):
    import app.main as main
    fresh = GlobalMetrics()
    fresh.record_turn("s1", "quiet", 1500, -60, ts=1796100000)
    fresh.record_turn("s2", "80dB", 2100, -30, ts=1796100100)
    monkeypatch.setattr(main, "metrics", fresh)
    c = TestClient(main.app)
    j = c.get("/api/metrics/export").json()
    assert j["count"] == 2 and j["rows"][0]["time_utc"].endswith("Z")
    assert c.get("/api/metrics/export?label=80dB").json()["count"] == 1
    csv_text = c.get("/api/metrics/export?format=csv").text
    assert csv_text.splitlines()[0] == "ts,time_utc,session,label,latency_ms,noise_db"
    assert len(csv_text.strip().splitlines()) == 3
    assert c.get("/api/metrics/export?format=xml").status_code == 422


def test_latency_report_from_export_and_cloud_logging():
    from scripts.latency_report import parse, report
    export = json.dumps({"rows": [{"label": "quiet", "latency_ms": 1000, "noise_db": -60, "session": "a", "ts": 1},
                                  {"label": "quiet", "latency_ms": 3000, "noise_db": -58, "session": "a", "ts": 2}]})
    logs = json.dumps([{"textPayload": 'INFO saathi.events {"event": "latency", "session": "b", "ts": 3, '
                                       '"ms": 2000, "noise": -30, "label": "80dB"}'},
                       {"textPayload": 'INFO saathi.events {"event": "turn", "session": "b"}'},
                       {"textPayload": "GET 200 /api/health"}])
    rows = parse(export) + parse(logs)
    assert len(rows) == 3
    md = report(rows)
    assert "| quiet | 2 | 1 | 2.00 s | 2.90 s | -59 |" in md
    assert "| 80dB | 1 | 1 | 2.00 s | 2.00 s | -30 |" in md
    assert "| 70dB | 0 | 0 | not measured" in md


def test_console_approve_requires_the_token(monkeypatch):
    import app.main as main
    c = TestClient(main.app)
    monkeypatch.setenv("CONSOLE_TOKEN", "s3cret-token")
    assert c.post("/api/knowledge/nope/approve").status_code == 401
    assert c.post("/api/knowledge/nope/approve", headers={"X-Console-Token": "wrong"}).status_code == 401
    assert c.post("/api/knowledge/nope/approve", headers={"X-Console-Token": "s3cret-token"}).status_code == 404
    monkeypatch.delenv("CONSOLE_TOKEN")
    assert c.post("/api/knowledge/nope/approve").status_code == 404   # no token configured: open (local dev)


def test_bench_sessions_never_mix_into_console_kpis():
    from app.core.metrics import LABELS
    g = GlobalMetrics()
    human = g.get("h1")
    human.e2e_latency_ms += [1800, 2000]
    human.turns = 2
    bench = g.get("b1")
    bench.label = "bench-10dB"
    bench.e2e_latency_ms += [9000, 9500]
    bench.turns = 2
    g.record_turn("b1", "bench-10dB", 9000)
    s = g.summary()
    assert s["sessions"] == 1 and s["turns"] == 2 and s["e2e_p95_ms"] < 2100
    assert g.export_rows("bench-10dB"), "benchmark rows stay exportable, labelled"
    assert {"bench-clean", "bench-20dB", "bench-10dB", "bench-5dB"} <= set(LABELS)
