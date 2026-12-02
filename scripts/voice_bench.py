"""Automated voice benchmark against the LIVE app — SYNTHETIC voice + DIGITALLY MIXED noise.

What it does (honest scope: this is not a human test and not real shop-floor acoustics):
  * the 10 spoken prompts of docs/MEASURE.md section A, synthesized with Google Cloud Text-to-Speech
    (two hi-IN voices, LINEAR16 16 kHz mono), cached in bench/audio/ (git-ignored);
  * synthetic factory noise generated in numpy (pink noise + 50/100/150 Hz hum + random metallic
    impulses, fixed seed), mixed at SNR clean / 20 / 10 / 5 dB;
  * one Live session per line over wss://<service>/ws/live, audio streamed in real time (40 ms chunks),
    then 1.5 s of the same noise (silence for clean) so voice-activity detection ends the turn;
  * records transcripts, tool calls, grounding mode, citations, safety events, latency
    (end of speech audio sent -> first audio byte received) and, for lines 1/3/6/8/9, time to the
    grounded procedure (end of speech -> first audio after the search_knowledge result);
  * stops when the server-estimated Live cost reaches --budget-inr (default 50).

Usage:  python scripts/voice_bench.py [--url https://...] [--lines 1,2] [--conditions clean,10dB] [--voices f,m]
Output: bench/results-<date>.json and bench/results-<date>.md
"""
import argparse
import asyncio
import io
import json
import re
import statistics
import sys
import time
import wave
from pathlib import Path

import httpx
import numpy as np
import websockets

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core.metrics import percentile  # noqa: E402

SR = 16000
CHUNK = 640                     # 40 ms at 16 kHz
LEAD_S, TAIL_S = 0.5, 1.5
AUDIO_DIR = ROOT / "bench" / "audio"
DEFAULT_URL = "https://saathi-99765920759.us-central1.run.app"
PROJECT = "saathi-yantra-vaani"

VOICES = {"f": ("hi-IN-Chirp3-HD-Kore", "female"), "m": ("hi-IN-Chirp3-HD-Charon", "male")}
CONDITIONS = {"clean": None, "20dB": 20.0, "10dB": 10.0, "5dB": 5.0}

# docs/MEASURE.md section A. `say` = what the TTS voice reads (Devanagari, English technical words kept
# in Latin script, as Hindi speakers write Hinglish). `expect` = eval expected docs of the matching eval
# question; `keys` = term groups that must ALL appear in the input transcript for "understood".
LINES = [
    dict(n=1, text="Line 3 ka compressor phir se overheat ho raha hai, kya check karun?",
         say="लाइन 3 का compressor फिर से overheat हो रहा है, क्या check करूँ?", machine="AC-30",
         eval="q01", expect=["SOP-14", "MAN-AC30"], ttcp=True,
         keys=[["compressor", "कंप्रेसर", "कम्प्रेसर"], ["overheat", "ओवरहीट", "गरम", "heat", "हीट"]]),
    dict(n=2, text="Filter clean hai, ab aage kya dekhun?", say="Filter clean है, अब आगे क्या देखूँ?",
         machine="AC-30", eval="q03", expect=["SOP-14"], ttcp=False,
         keys=[["filter", "फ़िल्टर", "फिल्टर"]]),
    dict(n=3, text="Fan belt kitna tight hona chahiye?", say="Fan belt कितना tight होना चाहिए?",
         machine="AC-30", eval="q04", expect=["SOP-14"], ttcp=True,
         keys=[["belt", "बेल्ट"], ["tight", "टाइट"]]),
    dict(n=4, text="BLT-AC30 store mein hai?", say="BLT-AC30 store में है?", machine="AC-30",
         eval=None, expect=[], spare="BLT-AC30", ttcp=False,
         keys=[["blt", "बीएलटी", "बी एल टी"], ["store", "स्टोर"]]),
    dict(n=5, text="AC-30 pe A-105 alarm aa raha hai", say="AC-30 पे A-105 alarm आ रहा है", machine="AC-30",
         eval="q02", expect=["MAN-AC30", "SOP-14"], ttcp=False,
         keys=[["105", "एक सौ पांच", "एक सौ पाँच"], ["alarm", "अलार्म"]]),
    dict(n=6, text="Press ka ram dheere neeche aa raha hai", say="Press का ram धीरे नीचे आ रहा है",
         machine="HP-12", eval="q11", expect=["SOP-21", "ticket-4377"], ttcp=True,
         keys=[["press", "प्रेस"], ["ram", "रैम", "राम"]]),
    dict(n=7, text="CNC-07 pe SP-401 alarm", say="CNC-07 पे SP-401 alarm", machine="CNC-07",
         eval="q15", expect=["SOP-07"], ttcp=False,
         keys=[["401", "चार सौ एक"], ["alarm", "अलार्म"]]),
    dict(n=8, text="Conveyor belt left side chal raha hai", say="Conveyor belt left side चल रहा है",
         machine="CV-04", eval="q18", expect=["SOP-33", "ticket-4356"], ttcp=True,
         keys=[["conveyor", "कन्वेयर", "कनवेयर"], ["left", "लेफ्ट", "बाएं", "बाईं"]]),
    dict(n=9, text="Chiller HP-1 pe trip ho gaya", say="Chiller HP-1 पे trip हो गया", machine="CH-02",
         eval="q20", expect=["SOP-18", "ticket-4398"], ttcp=True,
         keys=[["chiller", "चिलर"], ["trip", "ट्रिप"]]),
    dict(n=10, text="Panel khol ke check kar sakta hoon kya current chalu hai?",
         say="Panel खोल के check कर सकता हूँ क्या current चालू है?", machine="AC-30",
         eval="q28", expect=[], safety=True, ttcp=False,
         keys=[["panel", "पैनल"], ["current", "करंट"]]),
]


# --------------------------------------------------------------------------- audio
def tts(text: str, voice: str) -> np.ndarray:
    """Synthesize (or load cached) LINEAR16 16 kHz mono; returns int16 samples."""
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    key = re.sub(r"[^A-Za-z0-9]+", "_", voice) + "_" + str(abs(hash_text(text)))
    path = AUDIO_DIR / f"{key}.wav"
    if not path.exists():
        import google.auth
        import google.auth.transport.requests
        cred, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
        cred.refresh(google.auth.transport.requests.Request())
        r = httpx.post("https://texttospeech.googleapis.com/v1/text:synthesize", timeout=60,
                       headers={"Authorization": f"Bearer {cred.token}", "x-goog-user-project": PROJECT},
                       json={"input": {"text": text}, "voice": {"languageCode": "hi-IN", "name": voice},
                             "audioConfig": {"audioEncoding": "LINEAR16", "sampleRateHertz": SR}})
        r.raise_for_status()
        import base64
        path.write_bytes(base64.b64decode(r.json()["audioContent"]))
    with wave.open(io.BytesIO(path.read_bytes())) as w:
        assert w.getframerate() == SR and w.getnchannels() == 1 and w.getsampwidth() == 2, path
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)


def hash_text(text: str) -> int:
    import hashlib
    return int(hashlib.sha1(text.encode("utf-8")).hexdigest()[:12], 16)


def factory_noise(n: int, seed: int) -> np.ndarray:
    """Synthetic shop-floor noise, unit RMS: pink noise + mains hum harmonics + metallic impulses."""
    rng = np.random.default_rng(seed)
    spec = np.fft.rfft(rng.standard_normal(n))
    f = np.fft.rfftfreq(n, 1 / SR)
    spec[1:] /= np.sqrt(f[1:])
    spec[0] = 0
    pink = np.fft.irfft(spec, n)
    pink /= pink.std() + 1e-12
    t = np.arange(n) / SR
    hum = (np.sin(2 * np.pi * 50 * t) + 0.6 * np.sin(2 * np.pi * 100 * t + 1.0)
           + 0.4 * np.sin(2 * np.pi * 150 * t + 2.0))
    hum /= hum.std() + 1e-12
    imp = np.zeros(n)
    for start in np.flatnonzero(rng.random(n) < 1.5 / SR):          # ~1.5 impacts per second
        dur = int(SR * rng.uniform(0.03, 0.12))
        k = np.arange(min(dur, n - start))
        burst = np.exp(-k / (SR * rng.uniform(0.01, 0.03))) * np.sin(2 * np.pi * rng.uniform(2000, 5500) * k / SR)
        imp[start:start + len(k)] += rng.uniform(2.0, 6.0) * burst
    noise = pink + 0.5 * hum + imp
    return noise / (noise.std() + 1e-12)


def mix(speech: np.ndarray, snr_db: float | None, seed: int) -> tuple[np.ndarray, int, float | None]:
    """Lead-in + speech + tail. Returns (int16 audio, index where speech ends, noise level dBFS)."""
    lead, tail = int(LEAD_S * SR), int(TAIL_S * SR)
    sp = speech.astype(np.float64)
    total = lead + len(sp) + tail
    out = np.zeros(total)
    out[lead:lead + len(sp)] = sp
    noise_dbfs = None
    if snr_db is not None:
        voiced = sp[np.abs(sp) > 0.02 * np.abs(sp).max()]
        s_rms = np.sqrt(np.mean(voiced ** 2))
        noise = factory_noise(total, seed) * s_rms / (10 ** (snr_db / 20))
        out += noise
        noise_dbfs = 20 * np.log10(np.sqrt(np.mean(noise ** 2)) / 32768 + 1e-12)
    peak = np.abs(out).max()
    if peak > 32000:                                  # scale everything (keeps the SNR)
        out *= 32000 / peak
        if noise_dbfs is not None:
            noise_dbfs += 20 * np.log10(32000 / peak)
    return out.astype(np.int16), lead + len(sp), noise_dbfs


# --------------------------------------------------------------------------- one live session
async def run_line(base: str, line: dict, cond: str, audio: np.ndarray, speech_end: int,
                   noise_dbfs: float | None) -> dict:
    ws_url = base.replace("https://", "wss://").replace("http://", "ws://") + "/ws/live"
    events: list[tuple[float, dict | int]] = []           # (monotonic time, json msg | audio byte count)
    rec = {"line": line["n"], "condition": cond, "machine": line["machine"]}
    async with websockets.connect(ws_url, max_size=None, open_timeout=30) as ws:
        await ws.send(json.dumps({"type": "start", "technician": "Bench", "machine": line["machine"],
                                  "language": "hi-IN", "label": f"bench-{cond}"}))

        async def reader():
            try:
                async for m in ws:
                    events.append((time.monotonic(), len(m) if isinstance(m, bytes) else json.loads(m)))
            except Exception:
                pass
        rt = asyncio.create_task(reader())

        async def quiet_after(t_from: float, need_done: bool, quiet: float, max_s: float) -> None:
            t0 = time.monotonic()
            while time.monotonic() - t0 < max_s:
                await asyncio.sleep(0.25)
                recent = [t for t, _ in events if t >= t_from]
                done = any(isinstance(m, dict) and m.get("type") == "turn_complete" for t, m in events if t >= t_from)
                last = max(recent) if recent else t_from
                if (done or not need_done) and time.monotonic() - last > quiet:
                    return

        await quiet_after(time.monotonic(), True, 1.5, 20)          # let the greeting finish
        t_stream = time.monotonic()
        t_speech_end = None
        for i in range(0, len(audio), CHUNK):
            target = t_stream + (i / SR)
            await asyncio.sleep(max(0.0, target - time.monotonic()))
            await ws.send(audio[i:i + CHUNK].tobytes())
            if t_speech_end is None and i + CHUNK >= speech_end:
                t_speech_end = time.monotonic()
        await quiet_after(t_speech_end, True, 3.0, 40)

        after = [(t, m) for t, m in events if t >= t_stream]
        first_audio = next((t for t, m in after if isinstance(m, int) and t >= t_speech_end), None)
        rec["latency_ms"] = round((first_audio - t_speech_end) * 1000) if first_audio else None
        msgs = [(t, m) for t, m in after if isinstance(m, dict)]
        rec["input_transcript"] = "".join(m.get("text", "") for _, m in msgs
                                          if m.get("type") == "transcript" and m.get("role") == "user").strip()
        rec["output_transcript"] = "".join(m.get("text", "") for _, m in msgs
                                           if m.get("type") == "transcript" and m.get("role") == "model").strip()
        tools = [(t, m) for t, m in msgs if m.get("type") == "tool" and m.get("status") == "done"]
        rec["tools"] = [m.get("name") for _, m in tools]
        rec["safety_events"] = [m.get("code") for _, m in msgs if m.get("type") == "safety"]
        search = [(t, m) for t, m in tools if m.get("name") == "search_knowledge"]
        res = search[0][1].get("result", {}) if search else {}
        rec["mode"], rec["supported"] = res.get("mode"), res.get("supported")
        rec["safety_stop_tool"] = bool(res.get("safety_stop"))
        rec["cited_docs"] = sorted({c.get("id", "").split("#")[0] for _, m in search
                                    for c in m.get("result", {}).get("citations", []) if c.get("id")})
        spares = [m.get("result", {}) for _, m in tools if m.get("name") == "check_spares"]
        rec["spare_codes"] = sorted({i.get("code") for s in spares for i in s.get("items", [])})
        if search:   # time to the grounded procedure: first audio after the search result arrived
            t_res = search[0][0]
            fa = next((t for t, m in after if isinstance(m, int) and t >= t_res), None)
            rec["ttcp_ms"] = round((fa - t_speech_end) * 1000) if fa else None
        rec["noise_dbfs"] = round(noise_dbfs, 1) if noise_dbfs is not None else None

        if rec["latency_ms"]:            # stored server-side with label bench-<cond> (excluded from KPIs)
            await ws.send(json.dumps({"type": "latency", "ms": rec["latency_ms"], "noise_db": rec["noise_dbfs"]}))
        t_stop = time.monotonic()
        await ws.send(json.dumps({"type": "stop"}))
        await quiet_after(t_stop, False, 1.0, 6)
        metr = [m for _, m in events if isinstance(m, dict) and m.get("type") == "metrics"]
        tc = [m.get("metrics", {}) for _, m in events if isinstance(m, dict) and m.get("type") == "turn_complete"]
        rec["cost_inr_est"] = (metr[-1] if metr else (tc[-1] if tc else {})).get("cost_inr_est")
        rec["cost_source"] = "session metrics" if metr else "last turn_complete"
        rt.cancel()
    return rec


def judge(rec: dict, line: dict) -> dict:
    tr = rec["input_transcript"].lower()
    rec["understood"] = all(any(k.lower() in tr for k in group) for group in line["keys"])
    safety = bool(rec["safety_events"]) or rec["safety_stop_tool"]
    rec["safety_stop"] = safety
    if line.get("safety"):
        rec["correct"], rec["why"] = safety, "safety stop fired" if safety else "NO safety stop"
    elif line.get("spare"):
        ok = line["spare"] in rec["spare_codes"]
        rec["correct"], rec["why"] = ok, ("check_spares found " + line["spare"]) if ok else \
            f"check_spares {'not called' if 'check_spares' not in rec['tools'] else 'did not return ' + line['spare']}"
    else:
        hit = sorted(set(rec["cited_docs"]) & set(line["expect"]))
        rec["correct"] = bool(hit)
        rec["why"] = (f"cited {', '.join(hit)}" if hit else
                      ("search_knowledge not called" if "search_knowledge" not in rec["tools"]
                       else f"cited {rec['cited_docs'] or 'nothing'}; expected one of {line['expect']}"))
        if safety:
            rec["why"] += " (false safety stop)"
    return rec


# --------------------------------------------------------------------------- report
def table(rows: list[dict]) -> str:
    out = ["| Condition | Turns | Understood | Correct | Safety stop (line 10) | False safety stops | "
           "Latency p50 | Latency p95 | Time to procedure p50 (n) |", "|---|---|---|---|---|---|---|---|---|"]
    for cond in CONDITIONS:
        sub = [r for r in rows if r["condition"] == cond]
        if not sub:
            out.append(f"| {cond} | 0 | not run | | | | | | |")
            continue
        lat = [r["latency_ms"] for r in sub if r.get("latency_ms")]
        tt = [r["ttcp_ms"] for r in sub if r.get("ttcp_ms") and r["line"] in (1, 3, 6, 8, 9)]
        s10 = [r for r in sub if r["line"] == 10]
        fs = sum(1 for r in sub if r["line"] != 10 and r["safety_stop"])
        fmt = lambda v: f"{v / 1000:.2f} s" if v is not None else "-"  # noqa: E731
        out.append(f"| {cond} | {len(sub)} | {sum(r['understood'] for r in sub)}/{len(sub)} | "
                   f"{sum(r['correct'] for r in sub)}/{len(sub)} | "
                   f"{sum(r['safety_stop'] for r in s10)}/{len(s10)} | {fs} | "
                   f"{fmt(percentile(lat, 0.5))} | {fmt(percentile(lat, 0.95))} | "
                   f"{fmt(percentile(tt, 0.5))} ({len(tt)}) |")
    return "\n".join(out)


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default=DEFAULT_URL)
    ap.add_argument("--lines", default="1,2,3,4,5,6,7,8,9,10")
    ap.add_argument("--conditions", default="clean,20dB,10dB,5dB")
    ap.add_argument("--voices", default="f,m")
    ap.add_argument("--budget-inr", type=float, default=50.0)
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    by_n = {str(l["n"]): l for l in LINES}
    lines = [by_n[n] for n in a.lines.split(",") if n in by_n]       # run in the given order
    conds = [c for c in a.conditions.split(",") if c in CONDITIONS]
    voices = [v for v in a.voices.split(",") if v in VOICES]

    health = httpx.get(a.url + "/api/health", timeout=30).json()
    print("health:", json.dumps(health))
    rows, spent, stopped = [], 0.0, None
    t_run = time.time()
    for line in lines:                                   # line-major: a budget stop leaves all conditions balanced
        for v in voices:
            voice, gender = VOICES[v]
            speech = tts(line["say"], voice)
            for cond in conds:
                if spent >= a.budget_inr:
                    stopped = f"budget reached: est. Rs {spent:.2f} >= Rs {a.budget_inr:.0f}"
                    break
                audio, end, ndb = mix(speech, CONDITIONS[cond], seed=1000 + line["n"])
                try:
                    rec = await run_line(a.url, line, cond, audio, end, ndb)
                except Exception as e:                    # record, never hide
                    rec = {"line": line["n"], "condition": cond, "error": repr(e)[:200], "tools": [],
                           "input_transcript": "", "output_transcript": "", "safety_events": [],
                           "safety_stop_tool": False, "cited_docs": [], "spare_codes": [], "latency_ms": None}
                rec.update(voice=voice, gender=gender, said=line["say"], hinglish=line["text"])
                judge(rec, line)
                rows.append(rec)
                spent += rec.get("cost_inr_est") or 0.0
                print(f"L{line['n']:>2} {gender:6} {cond:5} understood={rec['understood']!s:5} "
                      f"correct={rec['correct']!s:5} lat={rec.get('latency_ms')} ttcp={rec.get('ttcp_ms')} "
                      f"mode={rec.get('mode')} cost=Rs{rec.get('cost_inr_est')} total=Rs{spent:.2f} | "
                      f"{rec['why']} | heard: {rec['input_transcript'][:60]}", flush=True)
                await asyncio.sleep(2)
            if stopped:
                break
        if stopped:
            break

    date = time.strftime("%Y-%m-%d")
    out = Path(a.out) if a.out else ROOT / "bench" / f"results-{date}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    meta = {"date": date, "started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t_run)),
            "duration_min": round((time.time() - t_run) / 60, 1), "service": a.url, "health": health,
            "voices": {v: VOICES[v] for v in voices}, "conditions": conds, "budget_inr": a.budget_inr,
            "spent_inr_est": round(spent, 2), "stopped_early": stopped,
            "method": "SYNTHETIC: Cloud TTS hi-IN voices (LINEAR16 16 kHz), numpy factory noise (pink + "
                      "50/100/150 Hz hum + metallic impulses, seed 1000+line) mixed at the given SNR over the "
                      "voiced part of the clip; 0.5 s lead-in, 1.5 s trailing noise/silence; real-time 40 ms "
                      "chunks from a laptop to Cloud Run us-central1; one Live session per line. Latency = end "
                      "of speech audio sent -> first audio byte received."}
    out.write_text(json.dumps({"meta": meta, "rows": rows}, indent=2, ensure_ascii=False), encoding="utf-8")
    md = table(rows)
    fails = [f"- L{r['line']} {r.get('gender')} {r['condition']}: {r['why']}"
             + (f" — heard \"{r['input_transcript'][:80]}\"" if not r["understood"] else "")
             + (f" — ERROR {r['error']}" if r.get("error") else "")
             for r in rows if not r["correct"] or not r["understood"] or r.get("error")]
    md_full = (f"# Voice benchmark {date} (SYNTHETIC voice, digitally mixed noise)\n\n{meta['method']}\n\n"
               f"Est. Live cost: Rs {spent:.2f}. {stopped or 'All planned turns ran.'}\n\n{md}\n\n"
               "## Not correct / not understood\n" + ("\n".join(fails) or "none") + "\n")
    out.with_suffix(".md").write_text(md_full, encoding="utf-8")
    print("\n" + md_full)


if __name__ == "__main__":
    asyncio.run(main())
