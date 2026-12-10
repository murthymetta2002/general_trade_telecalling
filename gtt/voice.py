"""Voice for the console (#32, #33, #34, #51, #52): Sarvam speech-to-text and text-to-speech around the same Agent.

Turn-based, not streaming (D-45): the browser records one retailer utterance (its own VAD ends it), posts it, and
plays the agent's reply. The server never holds audio after the turn. Without SARVAM_API_KEY the console falls back
to the browser's own speech recognition and synthesis, so the voice demo also works with no keys at all.

  python -m gtt.voice --spike    synthesise + transcribe one sentence per language -> docs/language_coverage.md
  python -m gtt.voice --bench    10 voice calls end to end (TTS'd retailer audio -> STT -> agent -> TTS); latency

Fault injection (#51): GTT_FAULT=stt or GTT_FAULT=tts makes that stage fail on every call.
"""
from __future__ import annotations

import argparse
import base64
import io
import os
import re
import statistics
import struct
import time
import unicodedata
import wave
from concurrent.futures import ThreadPoolExecutor

import httpx

from gtt import config

API = "https://api.sarvam.ai"
STT_MODEL = "saaras:v3"      # Saarika is legacy (#33); the language code is always passed explicitly (NFR-11)
TTS_MODEL = "bulbul:v3"

LANG_CODES = {"Hindi": "hi-IN", "English": "en-IN", "Tamil": "ta-IN", "Gujarati": "gu-IN", "Marathi": "mr-IN",
              "Telugu": "te-IN", "Kannada": "kn-IN", "Malayalam": "ml-IN", "Bengali": "bn-IN", "Odia": "od-IN",
              "Assamese": "as-IN"}
# Assamese TTS is behind Sarvam's beta gate (spike, 2026-12-10): Bengali TTS reads the shared Eastern Nagari script
# (D-46). STT for Assamese works and keeps as-IN.
TTS_FALLBACK = {"Assamese": "bn-IN"}
# The browser's own voices, used when there is no Sarvam key (BCP-47; Odia's is or-IN, not Sarvam's od-IN).
BROWSER_CODES = {**LANG_CODES, "Odia": "or-IN"}

SAMPLE = {
    "Hindi": "नमस्ते, इस बार पैराशूट के दस पैक चाहिए।",
    "English": "Hello, I need ten packs of Parachute this time.",
    "Tamil": "வணக்கம், இந்த முறை பாராசூட் பத்து பேக் வேண்டும்.",
    "Gujarati": "નમસ્તે, આ વખતે પેરાશૂટના દસ પેક જોઈએ.",
    "Marathi": "नमस्कार, या वेळी पॅराशूटचे दहा पॅक हवे आहेत.",
    "Telugu": "నమస్కారం, ఈసారి పారాచూట్ పది ప్యాక్‌లు కావాలి.",
    "Kannada": "ನಮಸ್ಕಾರ, ಈ ಬಾರಿ ಪ್ಯಾರಾಶೂಟ್ ಹತ್ತು ಪ್ಯಾಕ್ ಬೇಕು.",
    "Malayalam": "നമസ്കാരം, ഇത്തവണ പാരച്യൂട്ട് പത്ത് പാക്ക് വേണം.",
    "Bengali": "নমস্কার, এবার প্যারাশুটের দশটা প্যাক লাগবে।",
    "Odia": "ନମସ୍କାର, ଏଥର ପାରାସୁଟ ଦଶଟି ପ୍ୟାକ ଦରକାର।",
    "Assamese": "নমস্কাৰ, এইবাৰ পেৰাচুটৰ দহটা পেক লাগে।",
}


class SpeechError(Exception):
    """STT or TTS failed after its retry; the caller degrades (text reply, or the #51 apology path)."""


def available() -> bool:
    return bool(os.getenv("SARVAM_API_KEY") or config.SARVAM_API_KEY)


def _fault(stage: str) -> None:
    if stage in [f.strip() for f in os.getenv("GTT_FAULT", "").split(",")]:
        raise SpeechError(f"Injected fault: {stage.upper()} unavailable (GTT_FAULT={stage})")


def wav_seconds(data: bytes) -> float:
    """Length of a WAV clip; 0.0 when the bytes are not a readable WAV (e.g. webm from the browser)."""
    try:
        with wave.open(io.BytesIO(data)) as w:
            return w.getnframes() / float(w.getframerate())
    except (wave.Error, EOFError, struct.error):
        return 0.0


class Sarvam:
    """Thin REST client. One pooled httpx.Client for the process: reusing the TLS connection is the latency
    optimisation measured in docs/latency.md (#34)."""

    def __init__(self, key: str | None = None, timeout: float = 15.0, client: httpx.Client | None = None):
        self.key = key or os.getenv("SARVAM_API_KEY") or config.SARVAM_API_KEY
        self.client = client or httpx.Client(timeout=timeout, headers={"User-Agent": "gt-telecalling-agent/0.1"})

    def _post(self, path: str, **kw) -> dict:
        if not self.key:
            raise SpeechError("SARVAM_API_KEY is not set")
        last = ""
        for attempt in range(2):   # one retry on 429/5xx/network, inside the latency budget
            try:
                r = self.client.post(API + path, headers={"api-subscription-key": self.key}, **kw)
            except httpx.TransportError as e:
                last = f"{type(e).__name__}: {e}"
            else:
                if r.status_code == 200:
                    return r.json()
                last = f"HTTP {r.status_code}: {r.text[:200]}"
                if r.status_code != 429 and r.status_code < 500:
                    break
            if attempt == 0:
                time.sleep(0.4)
        raise SpeechError(last)

    def stt(self, audio: bytes, language: str, filename: str = "turn.wav", mime: str = "audio/wav",
            mode: str = "transcribe") -> str:
        """`mode="translit"` returns romanised text ("Parachute das pack bhej dijiye"), which is what the rule-based
        agent's NLU reads; the LLM gets the native script (`transcribe`). D-50."""
        _fault("stt")
        body = self._post("/speech-to-text", files={"file": (filename, audio, mime)},
                          data={"model": STT_MODEL, "language_code": LANG_CODES.get(language, "unknown"),
                                "mode": mode})
        return (body.get("transcript") or "").strip()

    def tts(self, text: str, language: str, parallel: bool = True) -> bytes:
        """One WAV for the whole reply. Sarvam's TTS time grows with the text, so a multi-sentence reply is
        synthesised one sentence per request, in parallel, and the clips are joined (#34: ~9.5 s -> ~3.8 s for a
        three-sentence reply in the 2026-12-10 measurement)."""
        _fault("tts")
        code = TTS_FALLBACK.get(language, LANG_CODES.get(language, "en-IN"))
        parts = split_sentences(text[:2400]) if parallel else [text[:2400]]

        def one(part: str) -> bytes:
            body = self._post("/text-to-speech", json={"text": part, "target_language_code": code,
                                                        "model": TTS_MODEL})
            return join_wavs([base64.b64decode(a) for a in body["audios"]])
        if len(parts) == 1:
            return one(parts[0])
        with ThreadPoolExecutor(max_workers=min(4, len(parts))) as pool:
            return join_wavs(list(pool.map(one, parts)))


SENTENCE_END = re.compile(r"(?<=[.!?।॥])\s+|\n+")


def split_sentences(text: str, min_chars: int = 25) -> list[str]:
    """Sentences, with very short ones merged into the previous (each request has a fixed overhead)."""
    out: list[str] = []
    for part in (p.strip() for p in SENTENCE_END.split(text)):
        if not part:
            continue
        if out and (len(part) < min_chars or len(out[-1]) < min_chars):
            out[-1] = f"{out[-1]} {part}"
        else:
            out.append(part)
    return out or [text]


def join_wavs(clips: list[bytes]) -> bytes:
    """Concatenate WAV clips of the same format into one WAV (Sarvam returns 16-bit mono at one rate)."""
    if len(clips) == 1:
        return clips[0]
    frames, params = [], None
    for c in clips:
        with wave.open(io.BytesIO(c)) as w:
            params = params or w.getparams()
            frames.append(w.readframes(w.getnframes()))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setparams(params)
        w.writeframes(b"".join(frames))
    return buf.getvalue()


_default: Sarvam | None = None


def client() -> Sarvam:
    global _default
    if _default is None:
        _default = Sarvam()
    return _default


# ---------------------------------------------------------------- spike (#52)
def spike(sarvam: Sarvam | None = None) -> list[dict]:
    sv = sarvam or Sarvam()
    rows = []
    for lang, text in SAMPLE.items():
        row = {"language": lang, "stt_code": LANG_CODES[lang], "tts_code": TTS_FALLBACK.get(lang, LANG_CODES[lang])}
        try:
            t = time.perf_counter()
            wav = sv.tts(text, lang)
            row["tts_ms"], row["audio_s"] = round((time.perf_counter() - t) * 1000), round(wav_seconds(wav), 1)
            t = time.perf_counter()
            heard = sv.stt(wav, lang)
            row["stt_ms"], row["heard"] = round((time.perf_counter() - t) * 1000), heard
            row["script_ok"] = _script(heard) == _script(text)
            row["number_ok"] = any(w in heard.lower() for w in NUMBER_TEN[lang])
        except SpeechError as e:
            row["error"] = str(e)[:120]
        rows.append(row)
    return rows


NUMBER_TEN = {"Hindi": ["दस", "10"], "English": ["ten", "10"], "Tamil": ["பத்து", "10"], "Gujarati": ["દસ", "10"],
              "Marathi": ["दहा", "10"], "Telugu": ["పది", "10"], "Kannada": ["ಹತ್ತು", "10"],
              "Malayalam": ["പത്ത്", "10"], "Bengali": ["দশ", "10"], "Odia": ["ଦଶ", "10"],
              "Assamese": ["দহ", "10"]}


def _script(text: str) -> str:
    """The writing system most letters belong to (DEVANAGARI, TAMIL, LATIN, ...)."""
    names = [unicodedata.name(ch, "?").split()[0] for ch in text if ch.isalpha()]
    return statistics.mode(names) if names else ""


def spike_markdown(rows: list[dict]) -> str:
    out = ["| Language | STT code | TTS code | TTS ms | Audio s | STT ms | Heard back | Script | 'ten' kept |",
           "|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        if "error" in r:
            out.append(f"| {r['language']} | {r['stt_code']} | {r['tts_code']} | - | - | - | ERROR: {r['error']} | - | - |")
            continue
        out.append(f"| {r['language']} | {r['stt_code']} | {r['tts_code']} | {r['tts_ms']} | {r['audio_s']} | "
                   f"{r['stt_ms']} | {r['heard']} | {'yes' if r['script_ok'] else 'NO'} | "
                   f"{'yes' if r['number_ok'] else 'NO'} |")
    return "\n".join(out)


# ---------------------------------------------------------------- latency bench (#34)
BENCH_LINES = {"Hindi": ["Haan ji, main hi bol raha hoon.", "Parachute ke das pack bhej dijiye.", "Bas itna hi.",
                         "Haan, confirm kar dijiye."],
               "English": ["Yes, speaking.", "Send ten packs of Parachute.", "That's all.", "Yes, confirm it."]}


def bench(calls: int = 10, pooled: bool = True, parallel: bool = True) -> list[dict]:
    """Voice calls end to end with real Sarvam audio and the rule-based agent (no LLM key needed for the agent).
    Per turn: STT, agent, TTS and total ms. `pooled=False` opens a new connection per request (the 'before')."""
    from gtt.agent.orchestrator import Agent
    from gtt.agent.rules import RuleBasedProvider
    from gtt.agent.session import CallSession
    from gtt.data.load import connect
    from gtt.data.repo import Repo

    def fresh() -> Sarvam:
        sv = Sarvam() if pooled else Sarvam(client=_OneShot())
        if not parallel:
            single = sv.tts
            sv.tts = lambda text, language: single(text, language, parallel=False)  # type: ignore[method-assign]
        return sv

    sv = fresh()
    repo = Repo(conn=connect(config.DB_PATH))
    retailers = [r for r in repo.conn.execute("SELECT retailer_id, preferred_language FROM retailers").fetchall()
                 if r[1] in BENCH_LINES][:calls]
    clips: dict[tuple[str, str], bytes] = {}
    turns = []
    for rid, lang in retailers:
        s = CallSession(rid, db_path=config.DB_PATH, log_dir=None, export_dir=None)
        agent = Agent(s, RuleBasedProvider())
        agent.start()
        for line in BENCH_LINES[lang]:
            if s.ended:
                break
            if (lang, line) not in clips:
                clips[(lang, line)] = sv.tts(line, lang)
            t = voice_turn(agent, clips[(lang, line)], "turn.wav", "audio/wav", sv)
            turns.append({"call": s.call_id, **t["latency"]})
        if not pooled:
            sv = fresh()
    return turns


class _OneShot(httpx.Client):
    """A client that closes its connections after every request: what an unpooled client does."""

    def post(self, *a, **kw):  # type: ignore[override]
        with httpx.Client(timeout=15.0) as c:
            return c.post(*a, **kw)


def percentiles(values: list[float]) -> tuple[float, float]:
    if not values:
        return 0.0, 0.0
    qs = statistics.quantiles(values, n=20, method="inclusive") if len(values) > 1 else [values[0]] * 19
    return statistics.median(values), qs[18]


# ---------------------------------------------------------------- one voice turn (used by the console)
def voice_turn(agent, audio: bytes, filename: str, mime: str, sv: Sarvam | None = None,
               asr_confidence: float | None = None) -> dict:
    """STT -> agent -> TTS for one retailer utterance. Never raises: an STT failure asks the retailer to repeat
    (twice in a row ends the call through the #51 apology path); a TTS failure returns text only."""
    sv = sv or client()
    s = agent.s
    lat: dict[str, int] = {}
    t0 = time.perf_counter()
    try:
        mode = "translit" if getattr(agent.llm, "name", "") == "rules" else "transcribe"
        heard = sv.stt(audio, s.language, filename, mime, mode=mode)
        s.stt_failures = 0
    except SpeechError as e:
        heard = None
        s.log("stt_failure", error=str(e)[:200])
        s.stt_failures = getattr(s, "stt_failures", 0) + 1
    lat["stt_ms"] = round((time.perf_counter() - t0) * 1000)
    s.speech["stt_audio_s"] = round(s.speech["stt_audio_s"] + (wav_seconds(audio) or len(audio) / 4000), 2)
    t1 = time.perf_counter()
    if heard is None and s.stt_failures >= 2:
        reply = agent._degrade("STT unavailable twice in a row")
    elif not heard:
        reply = REPEAT.get(s.language, REPEAT["English"])
        s.say("agent", reply)
    else:
        reply = agent.respond(heard, asr_confidence=asr_confidence)
    lat["agent_ms"] = round((time.perf_counter() - t1) * 1000)
    audio_b64, tts_error = None, None
    t2 = time.perf_counter()
    if reply:
        try:
            audio_b64 = base64.b64encode(sv.tts(reply, s.language)).decode()
            s.speech["tts_chars"] += len(reply)
        except SpeechError as e:
            tts_error = str(e)[:200]
            s.log("tts_failure", error=tts_error)
    lat["tts_ms"] = round((time.perf_counter() - t2) * 1000)
    lat["total_ms"] = round((time.perf_counter() - t0) * 1000)
    s.log("voice_latency", **lat)
    if s.ended:   # final totals including the goodbye's audio (the agent logged usage before TTS ran)
        s.log("usage", **s.usage, **s.speech)
    return {"heard": heard, "reply": reply, "audio_b64": audio_b64, "tts_error": tts_error, "latency": lat}


REPEAT = {
    "Hindi": "Maaf kijiye, awaaz saaf nahi aayi. Kya aap dobara bol sakte hain?",
    "English": "Sorry, I couldn't hear that clearly. Could you say it again?",
    "Tamil": "மன்னிக்கவும், சரியாகக் கேட்கவில்லை. மீண்டும் சொல்ல முடியுமா?",
    "Gujarati": "માફ કરશો, બરાબર સંભળાયું નહીં. ફરી કહેશો?",
    "Marathi": "माफ करा, नीट ऐकू आलं नाही. पुन्हा सांगाल का?",
    "Telugu": "క్షమించండి, సరిగ్గా వినిపించలేదు. మళ్ళీ చెప్పగలరా?",
    "Kannada": "ಕ್ಷಮಿಸಿ, ಸರಿಯಾಗಿ ಕೇಳಿಸಲಿಲ್ಲ. ಮತ್ತೊಮ್ಮೆ ಹೇಳುತ್ತೀರಾ?",
    "Malayalam": "ക്ഷമിക്കണം, വ്യക്തമായി കേട്ടില്ല. ഒന്നുകൂടി പറയാമോ?",
    "Bengali": "দুঃখিত, ঠিক শুনতে পাইনি। আরেকবার বলবেন?",
    "Odia": "କ୍ଷମା କରିବେ, ଠିକ୍ ଶୁଣିପାରିଲି ନାହିଁ। ଆଉ ଥରେ କହିବେ କି?",
    "Assamese": "ক্ষমা কৰিব, ভালদৰে শুনা নাপালোঁ। আকৌ এবাৰ ক'ব নেকি?",
}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--spike", action="store_true")
    ap.add_argument("--bench", action="store_true")
    ap.add_argument("--calls", type=int, default=10)
    a = ap.parse_args()
    if a.spike:
        print(spike_markdown(spike()))
    if a.bench:
        for pooled, parallel in ((False, False), (True, True)):
            turns = bench(a.calls, pooled, parallel)
            print(f"pooled={pooled} parallel_tts={parallel} turns={len(turns)}")
            for k in ("stt_ms", "agent_ms", "tts_ms", "total_ms"):
                p50, p95 = percentiles([t[k] for t in turns])
                print(f"  {k}: p50 {p50:.0f} ms, p95 {p95:.0f} ms")


if __name__ == "__main__":
    main()
