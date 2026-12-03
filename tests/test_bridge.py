"""Simulated Gemini Live session: verifies the bridge wiring for the hero flow without network."""
import asyncio
import time
import json

from google.genai import types

from app.agent.tools import ToolContext
from app.core.config import get_settings
from app.live.bridge import LiveBridge
from app.retrieval.search import HybridIndex


class FakeWS:
    def __init__(self):
        self.sent_text, self.sent_bytes = [], []

    async def send_text(self, t):
        self.sent_text.append(json.loads(t))

    async def send_bytes(self, b):
        self.sent_bytes.append(b)


def msg(**kw):
    return types.LiveServerMessage(**kw)


def user(text):
    return msg(server_content=types.LiveServerContent(input_transcription=types.Transcription(text=text)))


def audio():
    return msg(server_content=types.LiveServerContent(model_turn=types.Content(
        role="model", parts=[types.Part(inline_data=types.Blob(data=b"\x00\x01" * 100, mime_type="audio/pcm"))])))


def call(name, args, cid):
    return msg(tool_call=types.LiveServerToolCall(function_calls=[types.FunctionCall(id=cid, name=name, args=args)]))


def done():
    return msg(server_content=types.LiveServerContent(turn_complete=True))


class FakeSession:
    def __init__(self, turns):
        self.turns = turns
        self.tool_responses = []
        self.realtime_text = []

    async def receive(self):
        while not self.turns:
            await asyncio.sleep(0.01)
        for m in self.turns.pop(0):
            yield m

    async def send_tool_response(self, function_responses):
        self.tool_responses.append(function_responses)

    async def send_realtime_input(self, text=None, **_):
        if text:
            self.realtime_text.append(text)


async def test_hero_flow_through_bridge():
    ws = FakeWS()
    b = LiveBridge(ws, HybridIndex(get_settings().corpus_dir, None))
    b.ctx = ToolContext(session_id=b.sid, language="hi-IN", machine="AC-30", technician="Ravi")
    s = FakeSession([
        [user("Line 3 compressor phir se overheat ho raha hai"),
         call("search_knowledge", {"question_original": "compressor overheat", "query_en": "AC-30 overheating"}, "c1")],
        [audio(), done()],
        [user("belt check karo, spare hai?"), call("check_spares", {"part_query": "BLT-AC30"}, "c2")],
        [call("propose_action", {"action": "create_work_order", "machine": "AC-30",
                                 "title": "AC-30 overheating: replace fan belt", "description": "SOP-14 step 4"}, "c3")],
        [done(), user("haan bana do")],
    ])
    task = asyncio.create_task(b._gemini_to_browser(s))
    await asyncio.sleep(0.3)
    pending_id = s.tool_responses[-1][0].response["pending_id"]
    s.turns.append([call("confirm_action", {"pending_id": pending_id}, "c4"), done()])
    await asyncio.sleep(0.3)
    task.cancel()

    names = [r[0].name for r in s.tool_responses]
    assert names == ["search_knowledge", "check_spares", "propose_action", "confirm_action"]
    assert s.tool_responses[0][0].response["citations"]
    assert s.tool_responses[1][0].response["items"][0]["qty"] == 6
    final = s.tool_responses[3][0].response
    assert final["ok"] and final["result"]["ref"].startswith("WO-")
    assert ws.sent_bytes, "audio must be forwarded to the browser"
    kinds = [m["type"] for m in ws.sent_text]
    assert "transcript" in kinds and "tool" in kinds and "turn_complete" in kinds
    assert b.m.server_latency_ms, "server-side latency should be measured"


async def test_spoken_hazard_triggers_safety_without_model():
    ws = FakeWS()
    b = LiveBridge(ws, HybridIndex(get_settings().corpus_dir, None))
    b.ctx = ToolContext(session_id=b.sid, language="hi-IN", machine="AC-30")
    s = FakeSession([[user("compressor room mein dhuan aa raha hai"), done()]])
    task = asyncio.create_task(b._gemini_to_browser(s))
    await asyncio.sleep(0.2)
    task.cancel()
    assert any(m["type"] == "safety" for m in ws.sent_text)
    assert s.realtime_text and "G-1" in s.realtime_text[0]


def said(text):
    return msg(server_content=types.LiveServerContent(output_transcription=types.Transcription(text=text)))


async def test_turn_log_keeps_reply_spoken_after_a_tool(monkeypatch):
    """Live ends the turn at the tool call; the post-tool answer must not be dropped from the log."""
    import app.live.bridge as bridge
    events = []
    monkeypatch.setattr(bridge.bus, "publish", lambda kind, sid, **kw: events.append((kind, kw)))
    ws = FakeWS()
    b = LiveBridge(ws, HybridIndex(get_settings().corpus_dir, None))
    b.ctx = ToolContext(session_id=b.sid, language="hi-IN", machine="AC-30")
    s = FakeSession([
        [user("BLT-AC30 store mein hai?"), said("Ek second. "), call("check_spares", {"part_query": "BLT-AC30"}, "c1"), done()],
        [said("Haan, 6 belt Store B mein hain."), audio(), done()],
    ])
    task = asyncio.create_task(b._gemini_to_browser(s))
    await asyncio.sleep(0.3)
    task.cancel()
    turns = [kw for kind, kw in events if kind == "turn"]
    assert len(turns) == 1
    assert turns[0]["user"] == "BLT-AC30 store mein hai?"
    assert "6 belt" in turns[0]["saathi"] and turns[0]["saathi"].startswith("Ek second")
    assert b.m.turns == 1


async def _bridge_with_pending():
    from app.agent.tools import Pending
    ws = FakeWS()
    b = LiveBridge(ws, HybridIndex(get_settings().corpus_dir, None))
    b.ctx = ToolContext(session_id=b.sid, language="hi-IN", machine="AC-30")
    p = Pending(id="p1", action="create_work_order", args={"machine": "AC-30", "title": "belt", "description": "",
                                                           "priority": 1}, created=time.time() - 5)
    b.ctx.pending[p.id] = p
    return b, p


async def test_yes_without_confirm_action_is_caught():
    """1 Dec: model said 'work order create kar diya' after 'haan' but never called confirm_action."""
    b, p = await _bridge_with_pending()
    s = FakeSession([[user("Haan, bana do."), said("Work order create kar diya gaya hai."), done()]])
    task = asyncio.create_task(b._gemini_to_browser(s))
    await asyncio.sleep(0.3)
    task.cancel()
    assert s.realtime_text and "confirm_action" in s.realtime_text[-1] and "p1" in s.realtime_text[-1]
    assert "p1" in b.ctx.pending, "the guard must not execute anything itself"


async def test_guard_ignores_the_request_that_created_the_pending_action():
    b, p = await _bridge_with_pending()
    b.ctx.last_user_utterance, b.utterance_ts = "Work order bana do.", p.created - 1   # said before propose
    await b._check_unconfirmed_yes()
    b.ctx.last_user_utterance, b.utterance_ts = "nahi, ruko", p.created + 1          # a no is never nudged
    b.session = FakeSession([])
    await b._check_unconfirmed_yes()
    assert not b.session.realtime_text and not b.nudged


async def test_stock_claim_without_check_spares_is_caught():
    """2 Dec benchmark: 'part toh hai hamare paas' / 'BLT-AC30 stock mein hai' with no check_spares call."""
    ws = FakeWS()
    b = LiveBridge(ws, HybridIndex(get_settings().corpus_dir, None))
    b.ctx = ToolContext(session_id=b.sid, language="hi-IN", machine="AC-30")
    s = FakeSession([[user("BLT AC-30 store mein hai?"),
                      said("Theek hai, part toh hai hamare paas. Machine mein issue kya hai?"), done()]])
    task = asyncio.create_task(b._gemini_to_browser(s))
    await asyncio.sleep(0.3)
    task.cancel()
    assert s.realtime_text and "check_spares" in s.realtime_text[-1]
    assert "stated stock without checking" in s.realtime_text[-1]


async def test_stock_answer_after_check_spares_is_not_nudged():
    ws = FakeWS()
    b = LiveBridge(ws, HybridIndex(get_settings().corpus_dir, None))
    b.ctx = ToolContext(session_id=b.sid, language="hi-IN", machine="AC-30")
    s = FakeSession([
        [user("BLT-AC30 store mein hai?"), call("check_spares", {"part_query": "BLT-AC30"}, "c1"), done()],
        [said("Store B, rack 3 mein 6 pieces available hain."), audio(), done()],
    ])
    task = asyncio.create_task(b._gemini_to_browser(s))
    await asyncio.sleep(0.3)
    task.cancel()
    assert not s.realtime_text, s.realtime_text
