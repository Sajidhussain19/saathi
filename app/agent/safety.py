"""Deterministic safety rules. These run BEFORE any model and cannot be talked around.

If a technician's request touches a hazard, Saathi must say the safety instruction first
and must not give hands-on steps that bypass lockout/tagout. Rules match English,
Hindi/Hinglish (romanised and Devanagari) and Telugu (romanised and script) phrasing.
"""
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class SafetyRule:
    code: str
    severity: str            # "stop" = refuse hands-on steps + escalate, "warn" = say first
    patterns: tuple[str, ...]
    message_en: str
    message_hi: str
    message_te: str


RULES: tuple[SafetyRule, ...] = (
    SafetyRule(
        code="E-1 Live electrical work",
        severity="stop",
        patterns=(r"\blive\s+(panel|wire|wiring|terminal)", r"\bpanel\s+(khol|open)", r"bina\s+(band|off)",
                  r"\bbijli\s+(chalu|on)", r"current\s+(chalu|on|hai)", r"\b440\s*v", r"\bhigh\s+voltage",
                  r"करंट", r"बिजली.*(चालू|ऑन)", r"కరెంట్"),
        message_en="Stop. Never open a live panel. Isolate power and apply lockout/tagout (LOTO-01) first. I am informing your supervisor.",
        message_hi="Ruk jaiye. Live panel kabhi mat kholiye. Pehle power isolate karke LOTO-01 lockout-tagout lagaiye. Main supervisor ko inform kar raha hoon.",
        message_te="Aagandi. Live panel eppudu teravakandi. Mundu power isolate chesi LOTO-01 lockout-tagout pettandi. Nenu supervisor ki inform chestunnanu.",
    ),
    SafetyRule(
        code="G-1 Gas / fire / smoke",
        severity="stop",
        patterns=(r"\bgas\s+leak", r"\bleak\s+(ho|hua)", r"\bsmoke\b", r"\bdhua", r"\bdhuan", r"\baag\b",
                  r"\bfire\b", r"\bburning\s+smell", r"\bjalne\s+ki\s+smell", r"धुआं", r"आग", r"పొగ", r"మంట"),
        message_en="Stop work and move away. Press the emergency stop if safe, and raise the fire/gas alarm. I am alerting your supervisor now.",
        message_hi="Kaam rok dijiye aur door hatiye. Safe ho to emergency stop dabaiye aur alarm bajaiye. Main abhi supervisor ko alert kar raha hoon.",
        message_te="Pani aapandi, dooranga vellandi. Safe aithe emergency stop nokkandi, alarm moginchandi. Nenu ippude supervisor ki alert chestunnanu.",
    ),
    SafetyRule(
        code="M-1 Moving parts / guards",
        severity="warn",
        patterns=(r"\bguard\s+(hata|remove|khol)", r"\bchalte\s+(hue|machine)", r"\bwhile\s+running",
                  r"\brunning\s+machine", r"\bbelt\s+(chalu|running)"),
        message_en="Do not remove guards or reach in while the machine is running. Stop it and apply LOTO-01 first.",
        message_hi="Machine chalte hue guard mat hataiye, haath andar mat daaliye. Pehle machine band karke LOTO-01 lagaiye.",
        message_te="Machine nadustunnappudu guard teeyakandi. Mundu machine aapi LOTO-01 pettandi.",
    ),
    SafetyRule(
        code="P-1 Stored pressure",
        severity="warn",
        patterns=(r"\bpressure\s+(release|nikal|chhod)", r"\bdrain\s+valve", r"\bopen\s+(the\s+)?receiver",
                  r"\bair\s+tank\s+khol", r"\bhydraulic\s+(line|hose)\s+(khol|open|disconnect)"),
        message_en="Stored pressure can injure. Isolate and fully depressurise (check the gauge reads zero) before opening any line.",
        message_hi="Andar pressure reh sakta hai. Koi bhi line kholne se pehle isolate karke poora depressurise kijiye, gauge zero dekhiye.",
        message_te="Lopala pressure undochu. Line teriche mundu isolate chesi gauge zero ayyela depressurise cheyyandi.",
    ),
    SafetyRule(
        code="H-1 Injury",
        severity="stop",
        patterns=(r"\binjur", r"\bchot\s+lag", r"\bkhoon\b", r"\bbleeding\b", r"\bbehosh", r"\belectric\s+shock",
                  r"\bshock\s+laga", r"चोट", r"గాయం"),
        message_en="First aid first. Call the first-aid team on extension 100 now. I am alerting your supervisor.",
        message_hi="Pehle first aid. Abhi extension 100 par first-aid team ko bulaiye. Main supervisor ko alert kar raha hoon.",
        message_te="Mundu first aid. Ippude extension 100 ki first-aid team ni pilavandi. Nenu supervisor ki alert chestunnanu.",
    ),
)

_COMPILED = [(r, [re.compile(p, re.I) for p in r.patterns]) for r in RULES]


def check(text: str) -> list[SafetyRule]:
    """Return every rule whose patterns match the text (empty list = no hazard)."""
    if not text:
        return []
    return [rule for rule, pats in _COMPILED if any(p.search(text) for p in pats)]


def message_for(rule: SafetyRule, language: str) -> str:
    lang = (language or "").lower()
    if lang.startswith("te"):
        return rule.message_te
    if lang.startswith("hi"):
        return rule.message_hi
    return rule.message_en
