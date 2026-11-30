"""Latency and cost accounting. Numbers shown in the UI come from here, never invented."""
import statistics
import time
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


class GlobalMetrics:
    """Aggregates across sessions for the console KPI row."""

    def __init__(self) -> None:
        self.sessions: dict[str, SessionMetrics] = {}

    def get(self, sid: str) -> SessionMetrics:
        return self.sessions.setdefault(sid, SessionMetrics())

    def summary(self) -> dict:
        e2e = [x for m in self.sessions.values() for x in m.e2e_latency_ms]
        cost = sum(m.cost_usd() for m in self.sessions.values())
        resolved = sum(m.resolved for m in self.sessions.values())
        escalated = sum(m.escalated for m in self.sessions.values())
        s = get_settings()
        return {
            "sessions": len(self.sessions),
            "turns": sum(m.turns for m in self.sessions.values()),
            "e2e_p50_ms": percentile(e2e, 0.5),
            "e2e_p95_ms": percentile(e2e, 0.95),
            "resolved": resolved,
            "escalated": escalated,
            "cost_inr_est": round(cost * s.usd_to_inr, 2),
            "cost_per_resolved_inr_est": round(cost * s.usd_to_inr / resolved, 2) if resolved and cost > 0 else None,
        }


metrics = GlobalMetrics()
