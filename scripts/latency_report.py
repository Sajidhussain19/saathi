"""Turn per-turn latency measurements into a markdown table (p50 / p95 per label).

Inputs (auto-detected):
  * the live export:      python scripts/latency_report.py https://<service>/api/metrics/export
  * a saved export:       python scripts/latency_report.py turns.json   (or the .csv export)
  * Cloud Logging dump (survives restarts, see docs/RESULTS.md):
        gcloud logging read '<filter>' --format=json > logs.json
        python scripts/latency_report.py logs.json

Latency = browser-measured end of the technician's speech -> first Saathi audio.
Prints only what the data contains; labels with no turns are listed as "not measured".
"""
import csv
import io
import json
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core.metrics import LABELS, clean_label, percentile  # noqa: E402

MARKER = "saathi.events "


def _row(label, ms, noise, session, ts) -> dict | None:
    try:
        ms = float(ms)
    except (TypeError, ValueError):
        return None
    try:
        noise = float(noise) if noise not in (None, "") else None
    except ValueError:
        noise = None
    return {"label": clean_label(label), "latency_ms": ms, "noise_db": noise, "session": session or "",
            "ts": float(ts) if ts not in (None, "") else None}


def parse(text: str) -> list[dict]:
    """Rows from an export (JSON or CSV) or a `gcloud logging read --format=json` dump."""
    text = text.strip()
    if not text:
        return []
    if text[0] in "[{":
        data = json.loads(text)
        if isinstance(data, dict):                     # /api/metrics/export JSON
            rows = data.get("rows", [])
            return [r for r in (_row(x.get("label"), x.get("latency_ms"), x.get("noise_db"), x.get("session"),
                                     x.get("ts")) for x in rows) if r]
        out = []                                       # Cloud Logging entries
        for entry in data:
            payload = entry.get("textPayload") or ""
            if MARKER not in payload:
                continue
            ev = json.loads(payload.split(MARKER, 1)[1])
            if ev.get("event") != "latency":
                continue
            r = _row(ev.get("label"), ev.get("ms"), ev.get("noise"), ev.get("session"), ev.get("ts"))
            if r:
                out.append(r)
        return out
    reader = csv.DictReader(io.StringIO(text))         # CSV export
    return [r for r in (_row(x.get("label"), x.get("latency_ms"), x.get("noise_db"), x.get("session"), x.get("ts"))
                        for x in reader) if r]


def report(rows: list[dict]) -> str:
    lines = ["| Label | Turns | Sessions | p50 latency | p95 latency | Mean noise (dBFS, browser) |",
             "|---|---|---|---|---|---|"]
    for label in LABELS:
        sub = [r for r in rows if r["label"] == label]
        name = label or "(no label)"
        if not sub:
            if label:
                lines.append(f"| {name} | 0 | 0 | not measured | not measured | - |")
            continue
        ms = [r["latency_ms"] for r in sub]
        noise = [r["noise_db"] for r in sub if r["noise_db"] is not None]
        mean_noise = f"{sum(noise) / len(noise):.0f}" if noise else "-"
        sessions = len({r["session"] for r in sub})
        lines.append(f"| {name} | {len(sub)} | {sessions} | {percentile(ms, 0.5) / 1000:.2f} s | "
                     f"{percentile(ms, 0.95) / 1000:.2f} s | {mean_noise} |")
    ts = [r["ts"] for r in rows if r["ts"]]
    when = (f"{time.strftime('%Y-%m-%d %H:%M', time.gmtime(min(ts)))} - "
            f"{time.strftime('%Y-%m-%d %H:%M', time.gmtime(max(ts)))} UTC") if ts else "unknown dates"
    return (f"Latency = browser end-of-speech -> first audio. {len(rows)} turns, {when}.\n\n"
            + "\n".join(lines) + "\n")


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    src = sys.argv[1]
    if src.startswith("http"):
        url = src if "format=" in src else src + ("&" if "?" in src else "?") + "format=json"
        with urllib.request.urlopen(url, timeout=30) as r:   # noqa: S310 (our own service)
            text = r.read().decode("utf-8")
    else:
        text = Path(src).read_text(encoding="utf-8")
    print(report(parse(text)))


if __name__ == "__main__":
    main()
