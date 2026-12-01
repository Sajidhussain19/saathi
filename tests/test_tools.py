import json
import time

import pytest

from app.agent.tools import ToolContext, ToolRunner, approve_captured
from app.core.config import get_settings
from app.core.metrics import SessionMetrics
from app.retrieval.search import HybridIndex


@pytest.fixture
def runner():
    return ToolRunner(HybridIndex(get_settings().corpus_dir, None), SessionMetrics())


@pytest.fixture
def ctx():
    return ToolContext(session_id="t1", language="hi-IN", machine="AC-30", technician="Ravi")


async def propose(runner, ctx):
    r = await runner.run("propose_action", {"action": "create_work_order", "machine": "AC-30",
                                            "title": "AC-30 overheating: replace fan belt",
                                            "description": "Belt glazed. SOP-14 step 4.", "priority": 2}, ctx)
    assert r["ok"] and r["pending_id"]
    return r["pending_id"]


async def test_disallowed_tool_and_action(runner, ctx):
    assert "not allowed" in (await runner.run("delete_everything", {}, ctx))["error"]
    r = await runner.run("propose_action", {"action": "delete_asset", "machine": "AC-30", "title": "x"}, ctx)
    assert not r["ok"]


async def test_confirm_requires_spoken_yes(runner, ctx):
    pid = await propose(runner, ctx)
    ctx.last_user_utterance = "ruko, pehle check karta hoon"
    r = await runner.run("confirm_action", {"pending_id": pid}, ctx)
    assert not r["ok"] and "yes" in r["error"]
    ctx.last_user_utterance = "haan, bana do"
    r = await runner.run("confirm_action", {"pending_id": pid}, ctx)
    assert r["ok"] and r["result"]["ref"].startswith("WO-")


async def test_confirm_rejects_no_even_with_ok(runner, ctx):
    pid = await propose(runner, ctx)
    ctx.last_user_utterance = "nahi, ok nahi hai"
    assert not (await runner.run("confirm_action", {"pending_id": pid}, ctx))["ok"]


async def test_confirm_expires(runner, ctx):
    pid = await propose(runner, ctx)
    ctx.pending[pid].created -= get_settings().confirm_ttl_s + 1
    ctx.last_user_utterance = "haan"
    assert not (await runner.run("confirm_action", {"pending_id": pid}, ctx))["ok"]


async def test_unknown_pending_id(runner, ctx):
    ctx.last_user_utterance = "haan"
    assert not (await runner.run("confirm_action", {"pending_id": "nope"}, ctx))["ok"]


async def test_search_safety_stop(runner, ctx):
    r = await runner.run("search_knowledge", {"question_original": "panel khol ke current chalu hai check karun?",
                                              "query_en": "open live panel"}, ctx)
    assert r["safety_stop"] and "LOTO-01" in r["say_first"]


async def test_search_offline_is_extractive_with_citations(runner, ctx):
    r = await runner.run("search_knowledge", {"question_original": "compressor overheat ho raha hai",
                                              "query_en": "AC-30 compressor overheating checks"}, ctx)
    assert r["mode"] == "extractive" and r["citations"]
    assert any(c["cite"].startswith("SOP-14") for c in r["citations"])


async def test_spares_demo(runner, ctx):
    r = await runner.run("check_spares", {"part_query": "BLT"}, ctx)
    assert r["items"][0]["code"] == "BLT-AC30" and r["items"][0]["qty"] == 6


async def test_capture_and_approve(runner, ctx, env):
    r = await runner.run("capture_fix", {"machine": "AC-30", "symptom": "overheating at 3 pm",
                                         "fix": "cleaned cooler fins and replaced belt"}, ctx)
    assert r["ok"]
    rows = [json.loads(l) for l in (env / "captured.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    assert rows[-1]["status"] == "pending_review"
    assert approve_captured(str(env), r["id"])
    idx = HybridIndex(str(env), None)
    assert any(c.kind == "captured" for c in idx.chunks)


async def test_steps_done_gives_composer_full_sop_in_order(runner, ctx, monkeypatch):
    """30 Nov: after 'filter already checked' Saathi skipped SOP-14 step 2 (not in the top-5 hits)."""
    import app.agent.tools as tools
    seen = {}

    async def fake_compose(question, machine, language, hits, steps_done=None):
        seen["cites"] = [h.chunk.cite for h in hits]
        seen["steps_done"] = steps_done
        return {"supported": True, "steps": [], "spoken_answer": "", "citations": [], "mode": "composed"}

    monkeypatch.setattr(tools, "compose_grounded_answer", fake_compose)
    await runner.run("search_knowledge", {"question_original": "filter already check kar liya",
                                          "query_en": "AC-30 overheating next step after air filter",
                                          "machine": "AC-30", "steps_done": ["air intake filter checked"]}, ctx)
    assert seen["steps_done"] == ["air intake filter checked"]
    sop = [c for c in seen["cites"] if c.startswith("SOP-14 step")]
    assert sop == [f"SOP-14 step {n}" for n in range(1, 7)], seen["cites"]

    await runner.run("search_knowledge", {"question_original": "AC-30 overheat", "query_en": "AC-30 overheating",
                                          "machine": "AC-30"}, ctx)
    assert seen["steps_done"] == []
    first = [c for c in seen["cites"] if c.startswith("SOP-14 step")]
    assert first == [f"SOP-14 step {n}" for n in range(1, 7)], "first answer must not skip a step either"


def test_grounding_prompt_carries_steps_done():
    from app.agent.gemini import GROUNDING_PROMPT
    p = GROUNDING_PROMPT.format(question="q", machine="AC-30", language="hi-IN", sources="[1] x",
                                steps_done="air intake filter checked")
    assert "ALREADY done: air intake filter checked" in p and "NOT already done" in p
