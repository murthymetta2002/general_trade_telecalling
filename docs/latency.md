# Voice latency (#34)

`python -m gtt.voice --bench --calls 10` runs 10 voice calls end to end: 30 retailer turns in Hindi and English. Each retailer line is synthesised once with Sarvam TTS, then every turn goes through the real pipeline: Sarvam STT → the agent → Sarvam TTS of the reply. The agent is the rule-based one, so the numbers isolate the speech stages. With DeepSeek, add the LLM time per turn (the `LLM latency per turn` row in docs/eval_report.md). Measured on 2026-12-10 from a home connection in India.

A turn runs from the end of the retailer's utterance (the clip arrives) to the reply's audio being ready (STT + agent + TTS). This is server time; the browser adds its 0.75 s end-of-speech silence window.

| Run | STT p50 / p95 | Agent p50 / p95 | TTS p50 / p95 | **Turn p50 / p95** |
|---|---|---|---|---|
| Before: new connection per request, one TTS request per reply | 730 / 1338 ms | 48 / 101 ms | 2602 / 5523 ms | **3346 / 6469 ms** |
| After: pooled connection + parallel per-sentence TTS | 318 / 520 ms | 60 / 118 ms | 1638 / 4336 ms | **2104 / 4888 ms** |

## Optimisations applied
1. **One pooled HTTPS connection** (`Sarvam` keeps one `httpx.Client`). This saves the TLS handshake on every request: STT p50 dropped from 730 to 318 ms.
2. **Parallel per-sentence TTS** (D-49). Sarvam's TTS time grows with the text: a three-sentence reply took about 9.5 s in one request but about 3.8 s as three parallel requests. Short sentences are merged (each request has a fixed cost), and the clips are joined into one WAV.

## Against the target (p50 < 1.5 s, p95 < 2.5 s)
**Not met yet.** The remaining time is almost all Sarvam TTS: a short sentence still takes about 1.6–2 s on the REST endpoint, and the tail varies a lot (single requests from 0.7 s to 9.6 s in the same minute). Sample rate and model don't help: 8 kHz and 16 kHz were no faster, and `bulbul:v4-flash` was about 2× slower. The next levers, not built in this sprint:
- **Streaming TTS** (Sarvam's WebSocket API): play the first audio chunk while the rest is generated. This is the change that would bring the time to first audio under 1 s.
- **Speak the first sentence as soon as it is ready** instead of waiting for the whole reply. This is a smaller change in the same direction.
- **Pre-synthesised fillers** ("ek second…") for slow turns.

Every voice turn logs `voice_latency` (stt_ms, agent_ms, tts_ms, total_ms) to the call log, the console shows it under the reply box, and `python -m gtt.eval.metrics` reports p50/p95 over all voice calls.
