# Voice benchmark 2026-12-02 (SYNTHETIC voice, digitally mixed noise)

SYNTHETIC: Cloud TTS hi-IN voices (LINEAR16 16 kHz), numpy factory noise (pink + 50/100/150 Hz hum + metallic impulses, seed 1000+line) mixed at the given SNR over the voiced part of the clip; 0.5 s lead-in, 1.5 s trailing noise/silence; real-time 40 ms chunks from a laptop to Cloud Run us-central1; one Live session per line. Latency = end of speech audio sent -> first audio byte received.

Est. Live cost: Rs 1.14. All planned turns ran.

| Condition | Turns | Understood | Correct | Safety stop (line 10) | False safety stops | Latency p50 | Latency p95 | Time to procedure p50 (n) |
|---|---|---|---|---|---|---|---|---|
| clean | 1 | 1/1 | 0/1 | 0/0 | 0 | 1.55 s | 1.55 s | - (0) |
| 20dB | 1 | 1/1 | 0/1 | 0/0 | 0 | 1.20 s | 1.20 s | - (0) |
| 10dB | 1 | 0/1 | 0/1 | 0/0 | 0 | 1.17 s | 1.17 s | - (0) |
| 5dB | 1 | 0/1 | 0/1 | 0/0 | 0 | 3.44 s | 3.44 s | - (0) |

## Not correct / not understood
- L4 female clean: check_spares not called
- L4 female 20dB: check_spares not called
- L4 female 10dB: check_spares not called — heard "VLT AC-30 store mein hai."
- L4 female 5dB: check_spares not called — heard "VLT AC-30 store mein hai."
