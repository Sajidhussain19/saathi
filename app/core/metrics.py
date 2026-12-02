"""Latency and cost accounting. Numbers shown in the UI come from here, never invented."""
import statistics
import time
from collections import deque
from dataclasses import dataclass, field

from .config import get_settings


def percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    s = sorted(values)
    k = (len(s) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


@dataclass
class SessionMetrics:
    started: float = field(default_factory=time.time)
    turns: int = 0
    e2e_latency_ms: list[float] = field(default_factory=list)    # measured in the browser
    server_latency_ms: list[float] = field(default_factory=list) # transcript end -> first audio
    tool_latency_ms: dict[str, list[float]] = field(default_factory=dict)
    tokens: dict[str, int] = field(default_factory=lambda: {
        "audio_in": 0, "audio_out": 0, "text_in": 0, "text_out": 0})
    resolved: int = 0
    escalated: int = 0
    label: str = ""   # measurement label; "bench-*" = synthetic benchmark session

    def add_tool(self, name: str, ms: float) -> None:
        self.tool_latency_ms.setdefault(name, []).append(ms)

    def add_usage(self, usage) -> None:
        """Accumulate Live API usage_metadata (per-modality token counts)."""
        if usage is None:
            return
        for direction, details in (("in", usage.prompt_tokens_details), ("out", usage.response_tokens_details)):
            for d in details or []:
                modality = str(getattr(d, "modality", "")).upper()
                key = f"audio_{direction}" if "AUDIO" in modality else f"text_{direction}"
                self.tokens[key] += int(getattr(d, "token_count", 0) or 0)

    def cost_usd(self) -> float:
        s = get_settings()
        t = self.tokens
        return (t["audio_in"] * s.price_audio_in + t["audio_out"] * s.price_audio_out
                + t["text_in"] * s.price_text_in + t["text_out"] * s.price_text_out) / 1e6

    def summary(self) -> dict:
        s = get_settings()
        cost = self.cost_usd()
        return {
            "turns": self.turns,
            "e2e_p50_ms": percentile(self.e2e_latency_ms, 0.5),
            "e2e_p95_ms": percentile(self.e2e_latency_ms, 0.95),
            "server_p50_ms": percentile(self.server_latency_ms, 0.5),
            "tool_p50_ms": {k: statistics.median(v) for k, v in self.tool_latency_ms.items() if v},
            "tokens": self.tokens,
            "cost_usd_est": round(cost, 5),
            "cost_inr_est": round(cost * s.usd_to_inr, 2),
            "resolved": self.resolved,
            "escalated": self.escalated,
            "minutes": round((time.time() - self.started) / 60, 2),
        }


# Measurement labels a tester can pick on the setup screen (judge feedback #2/#3: noise test, study).
LABELS = ("", "quiet", "70dB", "80dB", "study",
          # automated benchmark (scripts/voice_bench.py): synthetic TTS voice + digitally mixed noise
          "bench-clean", "bench-20dB", "bench-10dB", "bench-5dB")


def is_synthetic(label: str) -> bool:
    return str(label or "").startswith("bench-")


def clean_label(value) -> str:
    v = str(value or "").strip()
    return v if v in LABELS else ""


class GlobalMetrics:
    """Aggregates across sessions for the console KPI row."""

    def __init__(self) -> None:
        self.sessions: dict[str, SessionMetrics] = {}
        # One row per measured turn, for /api/metrics/export. In memory only; every row is also
        # logged as a structured "latency" event, so Cloud Logging keeps it across restarts.
        self.turn_rows: deque[dict] = deque(maxlen=5000)

    def record_turn(self, session: str, label: str, latency_ms: float, noise_db=None, ts: float | None = None) -> dict:
        row = {"ts": round(ts or time.time(), 3), "session": session, "label": clean_label(label),
               "latency_ms": round(float(latency_ms), 1),
               "noise_db": round(float(noise_db), 1) if isinstance(noise_db, (int, float)) else None}
        self.turn_rows.append(row)
        return row

    def export_rows(self, label: str | None = None) -> list[dict]:
        return [r for r in self.turn_rows if label is None or r["label"] == label]

    def get(self, sid: str) -> SessionMetrics:
        return self.sessions.setdefault(sid, SessionMetrics())

    def summary(self) -> dict:
        """Console KPI row: human sessions only. Synthetic benchmark sessions ("bench-*") stay in
        /api/metrics/export and Cloud Logging, labelled, but never mix into these numbers."""
        real = [m for m in self.sessions.values() if not is_synthetic(m.label)]
        e2e = [x for m in real for x in m.e2e_latency_ms]
        cost = sum(m.cost_usd() for m in real)
        resolved = sum(m.resolved for m in real)
        escalated = sum(m.escalated for m in real)
        s = get_settings()
        return {
            "sessions": len(real),
            "turns": sum(m.turns for m in real),
            "e2e_p50_ms": percentile(e2e, 0.5),
            "e2e_p95_ms": percentile(e2e, 0.95),
            "resolved": resolved,
            "escalated": escalated,
            "cost_inr_est": round(cost * s.usd_to_inr, 2),
            "cost_per_resolved_inr_est": round(cost * s.usd_to_inr / resolved, 2) if resolved and cost > 0 else None,
        }


metrics = GlobalMetrics()
