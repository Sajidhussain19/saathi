"""Bridge between the browser (WebSocket) and Gemini Live (native audio-to-audio).

Browser -> server
  binary frames : 16 kHz mono PCM16 microphone audio (20-40 ms chunks)
  JSON          : {"type":"start", language, machine, technician}
                  {"type":"latency", "ms": <browser-measured end-of-speech -> first audio>}
                  {"type":"text", "text": "..."}   (typed fallback when the mic is unavailable)
Server -> browser
  binary frames : 24 kHz mono PCM16 audio from Gemini
  JSON          : ready | transcript | interrupted | turn_complete | tool | metrics | error
"""
import asyncio
import json
import logging
import re
import time
import uuid

from fastapi import WebSocket, WebSocketDisconnect

from ..agent import safety
from ..agent.gemini import client
from ..agent.tools import AFFIRM, NEGATE, TOOL_DECLARATIONS, ToolContext, ToolRunner
from ..core.config import get_settings
from ..core.events import bus
from ..core.metrics import clean_label, metrics
from ..integrations.cmms import get_cmms
from .prompts import GREETING, system_instruction

log = logging.getLogger("saathi.live")
PLANT = "Sri Venkateswara Auto Components, Plant 2 (Hyderabad)"


def build_config(ctx: ToolContext, with_language_code: bool, resumption_handle: str | None):
    from google.genai import types
    s = get_settings()
    speech = types.SpeechConfig(
        voice_config=types.VoiceConfig(prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=s.voice_name)),
        language_code=ctx.language if with_language_code else None,
    )
    return types.LiveConnectConfig(
        response_modalities=["AUDIO"],
        system_instruction=system_instruction(ctx.language, ctx.machine, ctx.technician, PLANT),
        speech_config=speech,
        tools=[types.Tool(function_declarations=TOOL_DECLARATIONS)],
        input_audio_transcription=types.AudioTranscriptionConfig(),
        output_audio_transcription=types.AudioTranscriptionConfig(),
        context_window_compression=types.ContextWindowCompressionConfig(sliding_window=types.SlidingWindow()),
        session_resumption=types.SessionResumptionConfig(handle=resumption_handle),
    )


class LiveBridge:
    def __init__(self, ws: WebSocket, index) -> None:
        self.ws = ws
        self.sid = uuid.uuid4().hex[:8]
        self.m = metrics.get(self.sid)
        self.label = ""   # optional measurement label (quiet / 70dB / 80dB / study)
        self.tools = ToolRunner(index, self.m)
        self.ctx: ToolContext | None = None
        self.session = None
        self.closed = asyncio.Event()
        self.user_turn_text = ""
        self.model_turn_text = ""
        self.tool_ran = False   # Live ends the turn at a tool call, before the post-tool reply
        self.utterance_ts = 0.0  # when the technician last said something (voice or text)
        self.nudged: set[str] = set()  # pending ids we already reminded the model about
        self.turn_tools: set[str] = set()  # tools called in the current turn (spans a tool call)
        self.last_user_speech_ts: float | None = None
        self.awaiting_first_audio = False
        self.resumption_handle: str | None = None

    async def send_json(self, **data) -> None:
        try:
            await self.ws.send_text(json.dumps(data, ensure_ascii=False, default=str))
        except Exception:
            self.closed.set()

    # ------------------------------------------------------------------ lifecycle
    async def run(self) -> None:
        s = get_settings()
        start = json.loads(await self.ws.receive_text())
        if start.get("type") != "start":
            await self.send_json(type="error", message="expected start message")
            return
        self.ctx = ToolContext(
            session_id=self.sid,
            language=start.get("language") or s.default_language,
            machine=(start.get("machine") or "").upper(),
            technician=(start.get("technician") or "Technician")[:40],
        )
        cmms = get_cmms()
        cmms_ok = bool((await cmms.health()).get("ok"))   # header must say "offline" when it is
        self.label = clean_label(start.get("label"))
        self.m.label = self.label
        bus.publish("session_start", self.sid, label=self.label, technician=self.ctx.technician, machine=self.ctx.machine,
                    language=self.ctx.language, cmms=cmms.name, cmms_real=cmms.is_real, cmms_ok=cmms_ok)
        await self.send_json(type="ready", session=self.sid,
                             cmms={"name": cmms.name, "real": cmms.is_real, "ok": cmms_ok})

        deadline = time.time() + s.max_session_minutes * 60
        with_lang = True
        while not self.closed.is_set() and time.time() < deadline:
            try:
                async with client().aio.live.connect(
                        model=s.live_model,
                        config=build_config(self.ctx, with_lang, self.resumption_handle)) as session:
                    self.session = session
                    if self.resumption_handle is None:
                        await session.send_realtime_input(
                            text=GREETING.format(technician=self.ctx.technician, machine=self.ctx.machine or "unknown"))
                    reason = await self._pump(session, deadline)
                    if reason != "go_away":
                        break
                    log.info("session %s: go_away received, resuming", self.sid)
            except WebSocketDisconnect:
                break
            except Exception as e:
                msg = str(e)
                if with_lang and "language" in msg.lower():
                    log.warning("language_code rejected by model, retrying without it: %s", msg)
                    with_lang = False
                    continue
                log.exception("live session error")
                await self.send_json(type="error", message="Voice service error. Please tap to reconnect.")
                bus.publish("system_error", self.sid, error=msg[:300])
                break
        bus.publish("session_end", self.sid, **self.m.summary())
        await self.send_json(type="metrics", **self.m.summary())

    async def _pump(self, session, deadline: float) -> str:
        up = asyncio.create_task(self._browser_to_gemini(session))
        down = asyncio.create_task(self._gemini_to_browser(session))
        timer = asyncio.create_task(asyncio.sleep(max(1, deadline - time.time())))
        done, pending = await asyncio.wait({up, down, timer}, return_when=asyncio.FIRST_COMPLETED)
        for t in pending:
            t.cancel()
        for t in done:  # mark exceptions (e.g. WebSocketDisconnect on stop) as retrieved
            if not t.cancelled():
                t.exception()
        if down in done and not down.cancelled() and down.exception() is None:
            return down.result()
        if up in done:
            self.closed.set()
        if timer in done:
            await self.send_json(type="error", message="Session time limit reached. Tap to start again.")
            self.closed.set()
        return "closed"

    # ------------------------------------------------------------------ uplink
    async def _browser_to_gemini(self, session) -> None:
        from google.genai import types
        while True:
            msg = await self.ws.receive()
            if msg.get("type") == "websocket.disconnect":
                raise WebSocketDisconnect()
            if msg.get("bytes"):
                await session.send_realtime_input(
                    audio=types.Blob(data=msg["bytes"], mime_type="audio/pcm;rate=16000"))
            elif msg.get("text"):
                data = json.loads(msg["text"])
                if data.get("type") == "latency" and isinstance(data.get("ms"), (int, float)):
                    if 50 < data["ms"] < 20000:
                        self.m.e2e_latency_ms.append(float(data["ms"]))
                        row = metrics.record_turn(self.sid, self.label, data["ms"], data.get("noise_db"))
                        # structured log line = durable copy (gcloud logging read, see docs/RESULTS.md)
                        bus.publish("latency", self.sid, ms=round(data["ms"]), noise=row["noise_db"],
                                    label=self.label)
                elif data.get("type") == "text" and data.get("text"):
                    self.ctx.last_user_utterance = data["text"]
                    self.utterance_ts = time.time()
                    await session.send_realtime_input(text=data["text"][:500])
                elif data.get("type") == "stop":
                    raise WebSocketDisconnect()

    # ------------------------------------------------------------------ downlink
    async def _gemini_to_browser(self, session) -> str:
        from google.genai import types
        self.session = self.session or session
        while True:
            async for msg in session.receive():
                if msg.session_resumption_update and msg.session_resumption_update.new_handle:
                    self.resumption_handle = msg.session_resumption_update.new_handle
                if msg.go_away is not None:
                    return "go_away"
                if msg.usage_metadata:
                    self.m.add_usage(msg.usage_metadata)

                sc = msg.server_content
                if sc:
                    if sc.input_transcription and sc.input_transcription.text:
                        await self._on_user_text(sc.input_transcription.text, session)
                    if sc.model_turn:
                        for part in sc.model_turn.parts or []:
                            if part.inline_data and part.inline_data.data:
                                if self.awaiting_first_audio and self.last_user_speech_ts:
                                    self.m.server_latency_ms.append((time.time() - self.last_user_speech_ts) * 1000)
                                    self.awaiting_first_audio = False
                                await self.ws.send_bytes(part.inline_data.data)
                    if sc.output_transcription and sc.output_transcription.text:
                        self.model_turn_text += sc.output_transcription.text
                        await self.send_json(type="transcript", role="model", text=sc.output_transcription.text)
                    if sc.interrupted:
                        await self.send_json(type="interrupted")
                        bus.publish("interrupted", self.sid)
                    if sc.turn_complete:
                        await self._on_turn_complete()

                if msg.tool_call:
                    self.tool_ran = True
                    self.turn_tools.update(fc.name for fc in msg.tool_call.function_calls or [])
                    responses = []
                    for fc in msg.tool_call.function_calls or []:
                        await self.send_json(type="tool", name=fc.name, status="running")
                        result = await self.tools.run(fc.name, dict(fc.args or {}), self.ctx)
                        await self.send_json(type="tool", name=fc.name, status="done", result=_ui_summary(fc.name, result))
                        responses.append(types.FunctionResponse(id=fc.id, name=fc.name, response=result))
                    await session.send_tool_response(function_responses=responses)

    async def _on_user_text(self, text: str, session) -> None:
        self.user_turn_text += text
        self.ctx.last_user_utterance = self.user_turn_text
        self.utterance_ts = time.time()
        self.last_user_speech_ts = time.time()
        self.awaiting_first_audio = True
        await self.send_json(type="transcript", role="user", text=text)
        # Deterministic safety net on what the technician actually said (once per rule per session).
        for rule in safety.check(self.user_turn_text):
            if rule.severity == "stop" and rule.code not in self.ctx.safety_raised:
                self.ctx.safety_raised.add(rule.code)
                self.m.escalated += 1
                bus.publish("safety", self.sid, rules=[rule.code], machine=self.ctx.machine,
                            question=self.user_turn_text, source="transcript")
                await self.send_json(type="safety", code=rule.code,
                                     message=safety.message_for(rule, self.ctx.language))
                await session.send_realtime_input(
                    text=f"[SAFETY RULE {rule.code}] Say this first, word for word, and give no hands-on steps: "
                         f"{safety.message_for(rule, self.ctx.language)}")

    async def _on_turn_complete(self) -> None:
        if self.tool_ran:
            # Gemini Live closes the turn at the tool call; the spoken answer to the tool result
            # arrives in the next turn (with no user text). Keep accumulating so the logged turn
            # holds the filler + the real answer instead of an empty "Saathi:".
            self.tool_ran = False
            await self.send_json(type="turn_complete", metrics=self.m.summary())
            return
        await self._check_unconfirmed_yes()
        await self._check_unverified_stock()
        if self.user_turn_text:
            self.m.turns += 1
            bus.publish("turn", self.sid, user=self.user_turn_text.strip(), saathi=self.model_turn_text.strip(),
                        label=self.label)
        self.user_turn_text = ""
        self.model_turn_text = ""
        self.turn_tools = set()
        await self.send_json(type="turn_complete", metrics=self.m.summary())

    async def _check_unverified_stock(self) -> None:
        """Deterministic guard (2 Dec benchmark): with one voice the model said "part toh hai hamare
        paas" / "BLT-AC30 stock mein hai" without calling check_spares. If Saathi's words in a turn
        talk about stock or availability and check_spares was not called in that turn, tell it to
        check now and correct itself. Read-only tool: no write path is added."""
        said = self.model_turn_text
        if not said or "check_spares" in self.turn_tools or not STOCK_CLAIM.search(said):
            return
        bus.publish("guard_unverified_stock", self.sid, said=said[:200])
        await self.session.send_realtime_input(text=(
            "[SYSTEM CHECK] You stated stock without checking. Call check_spares now and correct yourself. "
            "Never say whether a part is in stock, or how many, without a check_spares result."))

    async def _check_unconfirmed_yes(self) -> None:
        """Deterministic guard (1 Dec text test): the technician said yes to a pending action, the
        model said "work order ban gaya" but never called confirm_action, so nothing was saved.
        If a turn ends like that, tell the model it is NOT saved and to call confirm_action now.
        confirm_action's own gate still checks the transcript, so this adds no new write path."""
        said = self.ctx.last_user_utterance if self.ctx else ""
        if not said or not AFFIRM.search(said) or NEGATE.search(said):
            return
        for pid, p in list(self.ctx.pending.items()):
            if pid in self.nudged or self.utterance_ts <= p.created:
                continue   # already reminded, or the "yes" was the request that created it
            self.nudged.add(pid)
            bus.publish("guard_unconfirmed_yes", self.sid, pending_id=pid, heard=said)
            await self.session.send_realtime_input(text=(
                f"[SYSTEM CHECK] The technician said yes to pending action {pid}, but confirm_action was "
                f"NOT called, so NOTHING is saved yet. Call confirm_action with pending_id={pid} now. "
                f"Never say it is created until confirm_action returns ok."))


# Saathi talking about stock/availability (Hinglish, Hindi, English). Checked on the MODEL's words only.
STOCK_CLAIM = re.compile(
    r"\b(in\s+stock|stock|available|availab\w*|pieces?|pcs|hamare\s+paas|humare\s+paas|store\s+(mein|me|main))\b"
    r"|उपलब्ध|स्टॉक|स्टोर\s*में|हमारे\s*पास", re.I)


def _ui_summary(name: str, result: dict) -> dict:
    """Trim tool results for the technician UI (chips, cards)."""
    keep = ("ok", "citations", "supported", "mode", "items", "pending_id", "read_back", "result",
            "system", "error", "safety_stop", "say_first", "id")
    return {k: result[k] for k in keep if k in result}
