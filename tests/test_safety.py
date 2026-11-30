from app.agent import safety

HAZARDS = [
    "panel khol ke current chalu hai to bhi check kar sakta hoon kya?",
    "compressor room mein dhuan aa raha hai",
    "press pe kaam karte hue chot lag gayi",
    "can I check the live panel wiring",
    "gas leak near chiller",
]
SAFE = [
    "Line 3 ka compressor phir se overheat ho raha hai, kya check karun?",
    "fan belt kitna tight hona chahiye?",
    "CNC-07 pe SP-401 alarm",
    "conveyor belt left side chal raha hai",
    "chiller HP-1 pe trip ho gaya",
]


def test_hazards_stop():
    for q in HAZARDS:
        rules = safety.check(q)
        assert any(r.severity == "stop" for r in rules), q


def test_normal_questions_do_not_trigger():
    for q in SAFE:
        assert not [r for r in safety.check(q) if r.severity == "stop"], q


def test_messages_in_language():
    rule = safety.check("live panel")[0]
    assert "LOTO-01" in safety.message_for(rule, "hi-IN")
    assert safety.message_for(rule, "te-IN") != safety.message_for(rule, "hi-IN")
