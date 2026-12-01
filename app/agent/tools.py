"""The ONLY actions Saathi can take (whitelist), plus the two-phase confirmation gate.

Writes to the maintenance system happen in two steps:
  1. propose_action  -> stores a pending action and returns a read-back sentence
  2. confirm_action  -> executes ONLY if (a) the pending id exists for this session,
                        (b) it has not expired, and (c) the technician's own last utterance
                        (server-side transcript, not the model's claim) contains a clear "yes".
"""
import json
import logging
import re
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from ..core.config import get_settings
from ..core.events import bus
from ..integrations.cmms import CMMSError, get_cmms
from . import safety
from .gemini import compose_grounded_answer

log = logging.getLogger("saathi.tools")

AFFIRM = re.compile(
    r"\b(haan|haa|han|ha ji|haanji|yes|yeah|yep|ok|okay|theek|thik|sahi|confirm|kar\s*do|bana\s*do|"
    r"daal\s*do|chalega|avunu|sare|cheyyandi|please do|go ahead|done)\b|हाँ|हां|ठीक|అవును|సరే",
    re.I)
NEGATE = re.compile(r"\b(nahi|nahin|na|no|mat|ruko|wait|cancel|vaddu|kaadu)\b|नहीं|मत|వద్దు", re.I)

ALLOWED_ACTIONS = {"create_work_order", "log_fault"}


# --------------------------------------------------------------------------- declarations
TOOL_DECLARATIONS = [
    {
        "name": "search_knowledge",
        "description": ("Search the plant's manuals, SOPs, past tickets and approved field fixes and return a "
                        "grounded, cited answer. ALWAYS call this before giving any repair or troubleshooting "
                        "advice. Never answer technical questions from memory."),
        "parameters": {"type": "OBJECT", "properties": {
            "question_original": {"type": "STRING", "description": "The technician's question exactly as spoken (any language)."},
            "query_en": {"type": "STRING", "description": "The same question rewritten as a short English search query with machine names, symptoms, codes."},
            "machine": {"type": "STRING", "description": "Machine code if known, e.g. AC-30, CNC-07, HP-12, CV-04, CH-02."},
            "language": {"type": "STRING", "description": "Language to answer in: hi-IN, te-IN, ta-IN or en-IN."},
            "steps_done": {"type": "ARRAY", "items": {"type": "STRING"},
                           "description": ("Checks or steps the technician has ALREADY completed in this conversation, "
                                           "in short English, e.g. ['air intake filter checked']. Pass every one so far, "
                                           "so the answer gives the NEXT step in SOP order. Empty at the start.")},
        }, "required": ["question_original", "query_en"]},
    },
    {
        "name": "check_spares",
        "description": "Check live stock of a spare part in the store (real inventory system).",
        "parameters": {"type": "OBJECT", "properties": {
            "part_query": {"type": "STRING", "description": "Part code or name, e.g. 'BLT-AC30' or 'fan belt'."},
        }, "required": ["part_query"]},
    },
    {
        "name": "propose_action",
        "description": ("Prepare a write action (create_work_order or log_fault). Does NOT execute it. "
                        "Returns a read-back sentence you must say, then ask the technician to confirm."),
        "parameters": {"type": "OBJECT", "properties": {
            "action": {"type": "STRING", "enum": ["create_work_order", "log_fault"]},
            "machine": {"type": "STRING"},
            "title": {"type": "STRING", "description": "Short English title, e.g. 'AC-30 overheating: replace fan belt'."},
            "description": {"type": "STRING", "description": "English details: symptom, checks done, cited source."},
            "priority": {"type": "INTEGER", "description": "0 low, 1 normal, 2 high, 3 urgent (line stopped)."},
        }, "required": ["action", "machine", "title", "description"]},
    },
    {
        "name": "confirm_action",
        "description": "Execute a proposed action ONLY right after the technician clearly said yes to the read-back.",
        "parameters": {"type": "OBJECT", "properties": {
            "pending_id": {"type": "STRING"},
        }, "required": ["pending_id"]},
    },
    {
        "name": "cancel_action",
        "description": "Cancel a proposed action when the technician says no or wants changes.",
        "parameters": {"type": "OBJECT", "properties": {"pending_id": {"type": "STRING"}},
                       "required": ["pending_id"]},
    },
    {
        "name": "capture_fix",
        "description": ("After a problem is resolved, save what actually fixed it, in the technician's words, "
                        "for supervisor review. Ask 'what fixed it?' first."),
        "parameters": {"type": "OBJECT", "properties": {
            "machine": {"type": "STRING"},
            "symptom": {"type": "STRING", "description": "English summary of the symptom."},
            "fix": {"type": "STRING", "description": "English summary of what fixed it."},
            "original_words": {"type": "STRING", "description": "What the technician said, as spoken."},
        }, "required": ["machine", "symptom", "fix"]},
    },
    {
        "name": "escalate",
        "description": "Alert the supervisor when sources do not cover the problem, safety is involved, or the technician asks for a person.",
        "parameters": {"type": "OBJECT", "properties": {
            "reason": {"type": "STRING"}, "machine": {"type": "STRING"},
        }, "required": ["reason"]},
    },
]


# --------------------------------------------------------------------------- session state
@dataclass
class Pending:
    id: str
    action: str
    args: dict
    created: float = field(default_factory=time.time)


@dataclass
class ToolContext:
    session_id: str
    language: str
    machine: str = ""
    technician: str = "Technician"
    last_user_utterance: str = ""
    pending: dict[str, Pending] = field(default_factory=dict)
    safety_raised: set[str] = field(default_factory=set)


class ToolRunner:
    def __init__(self, index, metrics) -> None:
        self.index = index
        self.metrics = metrics

    async def run(self, name: str, args: dict, ctx: ToolContext) -> dict:
        handler = getattr(self, f"_t_{name}", None)
        if handler is None or name not in {d["name"] for d in TOOL_DECLARATIONS}:
            return {"error": f"Tool '{name}' is not allowed."}
        t0 = time.perf_counter()
        try:
            result = await handler(args or {}, ctx)
        except CMMSError as e:
            # Fail safe: never claim success. Tell the model exactly what to say.
            log.warning("cmms error in %s: %s", name, e)
            bus.publish("system_error", ctx.session_id, tool=name, error=str(e))
            result = {"ok": False, "error": str(e),
                      "say": "The maintenance system is not reachable right now. Nothing was saved. "
                             "Please note it on paper; I have alerted the supervisor."}
        ms = (time.perf_counter() - t0) * 1000
        self.metrics.add_tool(name, ms)
        bus.publish("tool", ctx.session_id, tool=name, args=args, ms=round(ms), ok=result.get("ok", True))
        return result

    # ---- knowledge -------------------------------------------------------
    async def _t_search_knowledge(self, a: dict, ctx: ToolContext) -> dict:
        question = a.get("question_original", "")
        query = a.get("query_en") or question
        machine = a.get("machine") or ctx.machine
        language = a.get("language") or ctx.language

        rules = safety.check(question) + safety.check(query)
        rules = list({r.code: r for r in rules}.values())
        if rules:
            for r in rules:
                ctx.safety_raised.add(r.code)
            bus.publish("safety", ctx.session_id, rules=[r.code for r in rules], machine=machine, question=question)
            if any(r.severity == "stop" for r in rules):
                self.metrics.escalated += 1
                return {"ok": True, "safety_stop": True,
                        "say_first": " ".join(safety.message_for(r, language) for r in rules),
                        "instruction": "Say say_first word for word. Do NOT give any hands-on steps. "
                                       "The supervisor has been alerted."}

        steps_done = a.get("steps_done") or []
        if isinstance(steps_done, str):
            steps_done = [steps_done]
        steps_done = [str(s)[:120] for s in steps_done][:10]

        hits = self.index.search(query, k=get_settings().top_k, machine=machine)
        hits = self._sop_in_order(hits)   # always: the step list must not skip a step
        answer = await compose_grounded_answer(question, machine, language, hits, steps_done=steps_done)
        bus.publish("answer", ctx.session_id, question=question, query=query, machine=machine,
                    supported=answer.get("supported"), mode=answer.get("mode"),
                    citations=answer.get("citations", []), steps=answer.get("steps", []))
        out = {"ok": True, **answer}
        if rules:   # warn-level rules: say them before the steps
            out["say_first"] = " ".join(safety.message_for(r, language) for r in rules)
        if answer.get("mode") == "composed" and not answer.get("supported"):
            out["instruction"] = ("The sources do not clearly cover this. Say so honestly, ask one clarifying "
                                  "question, or offer to escalate. Do NOT guess.")
        elif answer.get("mode") == "extractive":
            out["instruction"] = ("Summarise ONLY what these passages say, in the user's language, and name the "
                                  "citation label. If they do not answer the question, say so.")
        elif answer.get("mode") == "no_sources":
            out["instruction"] = "No sources found. Say you could not find it in the plant documents and offer to escalate."
        else:
            out["instruction"] = "Say spoken_answer naturally. Give one step at a time and check in."
        return out

    def _sop_in_order(self, hits: list, extra: int = 2) -> list:
        """Give the composer the top SOP's chunks in document order, so its step list never skips a step
        and it can pick the next undone one. Retrieval alone missed SOP-14 step 2 (top 5 = 1, 5, 3, 6, 4),
        and the Live model then walked that list without searching again (1 Dec text test)."""
        top = next((h for h in hits if h.chunk.kind == "sop"), None)
        if top is None:
            return hits
        from ..retrieval.search import Hit
        ordered = [Hit(c, top.score, None, None) for c in self.index.doc_chunks(top.chunk.doc_id)]
        others = [h for h in hits if h.chunk.doc_id != top.chunk.doc_id][:extra]
        return ordered + others

    async def _t_check_spares(self, a: dict, ctx: ToolContext) -> dict:
        cmms = get_cmms()
        items = await cmms.check_spares(a.get("part_query", ""))
        bus.publish("spares", ctx.session_id, query=a.get("part_query"), items=items,
                    system=cmms.name, real=cmms.is_real)
        return {"ok": True, "items": items, "system": cmms.name,
                "instruction": "Tell the technician the quantity and location. If zero, offer to raise a work order."}

    # ---- writes (two-phase) ---------------------------------------------
    async def _t_propose_action(self, a: dict, ctx: ToolContext) -> dict:
        action = a.get("action")
        if action not in ALLOWED_ACTIONS:
            return {"ok": False, "error": f"Action '{action}' is not allowed."}
        args = {
            "machine": (a.get("machine") or ctx.machine or "").upper(),
            "title": (a.get("title") or "").strip()[:120],
            "description": (a.get("description") or "").strip()[:2000],
            "priority": int(a.get("priority", 1) or 1),
        }
        if not args["machine"] or not args["title"]:
            return {"ok": False, "error": "machine and title are required"}
        args["description"] += f"\n\nRaised by voice via Saathi for {ctx.technician}."
        p = Pending(id=uuid.uuid4().hex[:8], action=action, args=args)
        ctx.pending[p.id] = p
        label = "work order" if action == "create_work_order" else "fault log"
        bus.publish("pending", ctx.session_id, pending_id=p.id, action=action, **args)
        return {"ok": True, "pending_id": p.id,
                "read_back": f"{label} for {args['machine']}: {args['title']} (priority {args['priority']})",
                "instruction": "Read this back in the user's language and ask: should I create it? "
                               "Call confirm_action only after a clear yes."}

    async def _t_confirm_action(self, a: dict, ctx: ToolContext) -> dict:
        s = get_settings()
        p = ctx.pending.get(a.get("pending_id", ""))
        if p is None:
            return {"ok": False, "error": "No such pending action. Propose it again."}
        if time.time() - p.created > s.confirm_ttl_s:
            ctx.pending.pop(p.id, None)
            return {"ok": False, "error": "Confirmation window expired. Read back again and ask."}
        said = ctx.last_user_utterance
        if not AFFIRM.search(said) or NEGATE.search(said):
            return {"ok": False, "error": "The technician has not clearly said yes yet.",
                    "heard": said, "instruction": "Ask again for a clear yes or no. Do not execute."}
        cmms = get_cmms()
        if p.action == "create_work_order":
            res = await cmms.create_work_order(p.args["machine"], p.args["title"], p.args["description"],
                                               p.args["priority"])
        else:
            res = await cmms.log_fault(p.args["machine"], f"{p.args['title']}. {p.args['description']}")
        ctx.pending.pop(p.id, None)
        self.metrics.resolved += 1
        bus.publish("action_done", ctx.session_id, action=p.action, result=res, system=cmms.name,
                    real=cmms.is_real, confirmed_by=said, **p.args)
        return {"ok": True, "result": res, "system": cmms.name,
                "instruction": f"Confirm it is done and say the reference {res.get('ref')}."}

    async def _t_cancel_action(self, a: dict, ctx: ToolContext) -> dict:
        p = ctx.pending.pop(a.get("pending_id", ""), None)
        bus.publish("cancelled", ctx.session_id, pending_id=a.get("pending_id"))
        return {"ok": True, "cancelled": bool(p)}

    # ---- knowledge capture & escalation ----------------------------------
    async def _t_capture_fix(self, a: dict, ctx: ToolContext) -> dict:
        root = Path(get_settings().corpus_dir)
        entry = {
            "id": uuid.uuid4().hex[:6].upper(),
            "machine": (a.get("machine") or ctx.machine).upper(),
            "symptom": a.get("symptom", ""), "fix": a.get("fix", ""), "cause": a.get("cause", "see fix"),
            "original_words": a.get("original_words", ""), "technician": ctx.technician,
            "date": time.strftime("%Y-%m-%d"), "status": "pending_review",
        }
        with (root / "captured.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        try:
            await get_cmms().add_note(entry["machine"], f"{entry['symptom']} -> {entry['fix']} (pending review)")
        except CMMSError as e:
            log.warning("could not post note to CMMS: %s", e)
        bus.publish("knowledge_captured", ctx.session_id, **entry)
        return {"ok": True, "id": entry["id"],
                "instruction": "Thank the technician; say a supervisor will review it before it is used."}

    async def _t_escalate(self, a: dict, ctx: ToolContext) -> dict:
        self.metrics.escalated += 1
        bus.publish("escalation", ctx.session_id, reason=a.get("reason"), machine=a.get("machine") or ctx.machine)
        return {"ok": True, "instruction": "Tell the technician the supervisor has been alerted."}


def approve_captured(corpus_dir: str, entry_id: str) -> bool:
    """Supervisor approval: flips status so the next index reload makes it searchable."""
    p = Path(corpus_dir) / "captured.jsonl"
    if not p.exists():
        return False
    lines, found = [], False
    for line in p.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        e = json.loads(line)
        if e["id"] == entry_id:
            e["status"], found = "approved", True
        lines.append(json.dumps(e, ensure_ascii=False))
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return found
