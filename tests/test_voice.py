"""Voice (#32 #33 #34 #35 #38 #51 #52): Sarvam client, one voice turn, console endpoints. Sarvam is mocked."""
import base64
import io
import json
import shutil
import wave

import httpx
import pytest
from fastapi.testclient import TestClient

from gtt import api, config, console, voice
from gtt.agent.llm import ScriptedProvider
from gtt.agent.orchestrator import Agent
from gtt.agent.session import CallSession
from tests.test_console import SCRIPT


def wav_bytes(seconds=1.0, rate=8000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(rate)
        w.writeframes(b"\0\0" * int(rate * seconds))
    return buf.getvalue()


class FakeSarvam:
    """Records requests; STT returns the queued transcripts, TTS returns a 1 s WAV."""

    def __init__(self, heard=(), stt_status=200, tts_status=200, first_status=None):
        self.heard, self.requests = list(heard), []
        self.stt_status, self.tts_status, self.first_status = stt_status, tts_status, first_status

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.first_status and len(self.requests) == 1:
            return httpx.Response(self.first_status, text="busy")
        if request.url.path == "/speech-to-text":
            if self.stt_status != 200:
                return httpx.Response(self.stt_status, text="stt down")
            return httpx.Response(200, json={"transcript": self.heard.pop(0) if self.heard else ""})
        if self.tts_status != 200:
            return httpx.Response(self.tts_status, text="tts down")
        return httpx.Response(200, json={"audios": [base64.b64encode(wav_bytes()).decode()]})

    def client(self) -> voice.Sarvam:
        return voice.Sarvam(key="test", client=httpx.Client(transport=httpx.MockTransport(self)))


@pytest.fixture(autouse=True)
def _fast_retry(monkeypatch):
    monkeypatch.setattr(voice.time, "sleep", lambda s: None)


def test_wav_seconds():
    assert voice.wav_seconds(wav_bytes(2.0)) == pytest.approx(2.0)
    assert voice.wav_seconds(b"webm-bytes") == 0.0


def test_stt_passes_language_and_model_explicitly():
    fake = FakeSarvam(heard=["নমস্কাৰ"])
    assert fake.client().stt(b"x", "Assamese") == "নমস্কাৰ"
    body = fake.requests[0].content.decode("utf-8", "replace")
    assert "as-IN" in body and voice.STT_MODEL in body   # never auto-detect: short Assamese reads as Bengali


def test_assamese_tts_falls_back_to_bengali_voice():
    fake = FakeSarvam()
    fake.client().tts("নমস্কাৰ", "Assamese")
    assert json.loads(fake.requests[0].content)["target_language_code"] == "bn-IN"
    fake.client().tts("வணக்கம்", "Tamil")
    assert json.loads(fake.requests[1].content)["target_language_code"] == "ta-IN"


def test_every_dataset_language_has_a_speech_path():
    from gtt.agent.tools import LANGUAGES
    for lang in LANGUAGES:
        assert lang in voice.LANG_CODES and lang in voice.BROWSER_CODES and lang in voice.REPEAT


def test_429_is_retried_once_and_recovers():
    fake = FakeSarvam(heard=["haan"], first_status=429)
    assert fake.client().stt(b"x", "Hindi") == "haan" and len(fake.requests) == 2


def test_400_is_not_retried():
    fake = FakeSarvam(stt_status=400)
    with pytest.raises(voice.SpeechError, match="400"):
        fake.client().stt(b"x", "Hindi")
    assert len(fake.requests) == 1


def test_no_key_is_a_speech_error():
    with pytest.raises(voice.SpeechError, match="SARVAM_API_KEY"):
        voice.Sarvam(key=None).stt(b"x", "Hindi")
    assert voice.available() is False


@pytest.fixture()
def agent(db_path, tmp_path):
    s = CallSession("R003", db_path=db_path, log_dir=tmp_path, export_dir=tmp_path / "orders")
    a = Agent(s, ScriptedProvider(list(SCRIPT)))
    a.start()
    return a


def logged(agent, kind):
    path = agent.s.log_dir / f"{agent.s.call_id}.jsonl"
    return [e for e in map(json.loads, path.read_text(encoding="utf-8").splitlines()) if e.get("kind") == kind]


def test_voice_turn_runs_the_same_agent_and_logs_latency(agent):
    out = voice.voice_turn(agent, wav_bytes(1.5), "t.wav", "audio/wav", FakeSarvam(heard=["Haan main hi hoon"]).client())
    assert out["heard"] == "Haan main hi hoon" and out["reply"] == "Dhanyavaad! Kya chahiye?"
    assert out["audio_b64"] and out["tts_error"] is None
    assert agent.s.identity_verified                       # the text-mode tool ran: no duplicated voice logic
    assert set(out["latency"]) == {"stt_ms", "agent_ms", "tts_ms", "total_ms"}
    assert logged(agent, "voice_latency")[-1]["total_ms"] >= 0
    assert agent.s.speech["stt_audio_s"] == pytest.approx(1.5) and agent.s.speech["tts_chars"] > 0


def test_silence_asks_to_repeat_without_an_agent_turn(agent):
    before = len(agent.messages)
    out = voice.voice_turn(agent, wav_bytes(), "t.wav", "audio/wav", FakeSarvam(heard=[""]).client())
    assert out["reply"] == voice.REPEAT[agent.s.language] and len(agent.messages) == before


def test_tts_failure_returns_text_only(agent):
    out = voice.voice_turn(agent, wav_bytes(), "t.wav", "audio/wav",
                           FakeSarvam(heard=["Haan main hi hoon"], tts_status=500).client())
    assert out["reply"] and out["audio_b64"] is None and "500" in out["tts_error"]
    assert not agent.s.ended and logged(agent, "tts_failure")


@pytest.mark.parametrize("stage", ["stt", "tts"])
def test_env_fault_flag_injects_speech_failures(agent, monkeypatch, stage):
    monkeypatch.setenv("GTT_FAULT", stage)
    sv = FakeSarvam(heard=["Haan main hi hoon"] * 3).client()
    with pytest.raises(voice.SpeechError, match="Injected"):
        (sv.stt(b"x", "Hindi") if stage == "stt" else sv.tts("x", "Hindi"))


def test_stt_down_twice_apologises_books_callback_and_never_confirms(agent, monkeypatch):
    monkeypatch.setenv("GTT_FAULT", "stt")
    sv = FakeSarvam().client()
    first = voice.voice_turn(agent, wav_bytes(), "t.wav", "audio/wav", sv)
    assert first["reply"] == voice.REPEAT[agent.s.language] and not agent.s.ended
    second = voice.voice_turn(agent, wav_bytes(), "t.wav", "audio/wav", sv)
    assert agent.s.ended and agent.s.outcome == "TECH_FAILURE" and second["reply"]
    rows = agent.s.store.conn.execute("SELECT type FROM events WHERE call_id = ?", (agent.s.call_id,)).fetchall()
    types = [r[0] for r in rows]
    assert "CALLBACK" in types and "TECH_FAILURE" in types
    assert agent.s.order is None and agent.s.cart.status != "CONFIRMED"


# ---------------------------------------------------------------- console endpoints
@pytest.fixture()
def client(db_path, tmp_path, monkeypatch):
    p = tmp_path / "console.db"
    shutil.copy(db_path, p)
    monkeypatch.setattr(config, "DB_PATH", p)
    mgr = console.CallManager(provider_factory=lambda: ScriptedProvider(list(SCRIPT)), log_dir=tmp_path / "logs",
                              export_dir=tmp_path / "orders")
    monkeypatch.setattr(console, "manager", mgr)
    return TestClient(api.app)


def test_voice_status_without_key_tells_the_browser_to_use_its_own_speech(client):
    s = client.get("/voice/status").json()
    assert s["server_speech"] is False and s["browser_codes"]["Odia"] == "or-IN"


def test_voice_endpoint_refuses_without_key(client):
    cid = client.post("/calls", json={"contact_id": "TEST-0003", "at": "15:30"}).json()["call"]["call_id"]
    r = client.post(f"/calls/{cid}/voice", content=wav_bytes(), headers={"Content-Type": "audio/wav"})
    assert r.status_code == 503


def test_dial_then_voice_turns_reach_the_cart_and_low_confidence_is_repeated_back(client, monkeypatch):
    fake = FakeSarvam(heard=["Haan main hi hoon", "Parachute 500 ml ke 8 [noise]"])
    monkeypatch.setattr(voice, "_default", fake.client())
    monkeypatch.setattr(config, "SARVAM_API_KEY", "test")
    cid = client.post("/calls", json={"contact_id": "TEST-0003", "at": "15:30"}).json()["call"]["call_id"]
    opening = client.post(f"/calls/{cid}/speak", json={"text": "Namaste"}).json()
    assert opening["audio_b64"]
    r = client.post(f"/calls/{cid}/voice", content=wav_bytes(), headers={"Content-Type": "audio/wav"}).json()
    assert r["call"]["identity_verified"] and r["audio_b64"]
    r = client.post(f"/calls/{cid}/voice?asr_confidence=0.3", content=wav_bytes(),
                    headers={"Content-Type": "audio/webm;codecs=opus"}).json()
    assert r["call"]["cart"]["lines"] == []                        # CS18: an unclear quantity is never added
    assert any(t["error"] == "CONFIRM_HEARD_QUANTITY" for t in r["call"]["tools"])
    assert fake.requests[-2].headers["content-type"].startswith("multipart/form-data")


def test_console_page_has_voice_controls(client):
    html = client.get("/console").text
    assert 'id="voiceon"' in html and "Voice.begin(r.call)" in html and "bargeIn()" in html


def test_metrics_report_voice_latency_speech_usage_and_failures(agent, db_path, monkeypatch):
    from gtt.eval import metrics
    sv = FakeSarvam(heard=["Haan main hi hoon"]).client()
    voice.voice_turn(agent, wav_bytes(2.0), "t.wav", "audio/wav", sv)
    monkeypatch.setenv("GTT_FAULT", "tts")
    voice.voice_turn(agent, wav_bytes(1.0), "t.wav", "audio/wav", FakeSarvam(heard=[""]).client())
    calls = metrics.collect(agent.s.log_dir, db_path)
    m = next(c for c in calls if c.call_id == agent.s.call_id)
    assert len(m.voice_latency_ms) == 2 and m.tech_failures == 1
    agg = metrics.aggregate(calls)
    assert agg["voice_turns"] == 2 and "Voice turn latency" in metrics.render(agg, "test")


def test_split_sentences_merges_short_ones():
    assert voice.split_sentences("Ji, Parachute 500 ml ke 8 pack add kar diye. Kuch aur?") == \
        ["Ji, Parachute 500 ml ke 8 pack add kar diye. Kuch aur?"]
    parts = voice.split_sentences("Parachute ke 8 pack add kar diye hain. Saffola Gold ke 4 pack bhi bhej doon? "
                                  "नमस्ते, आपको कितने पैक चाहिए। ठीक है।")
    assert len(parts) == 3 and parts[-1].endswith("ठीक है।")


def test_multi_sentence_tts_is_parallel_and_joined_into_one_wav():
    fake = FakeSarvam()
    wav = fake.client().tts("Parachute ke 8 pack add kar diye hain. Saffola Gold ke 4 pack bhi bhej doon? "
                            "Kuch aur chahiye aapko aaj?", "Hindi")
    assert len(fake.requests) == 3 and voice.wav_seconds(wav) == pytest.approx(3.0)


def test_rule_agent_gets_romanised_stt_and_the_llm_gets_native_script(db_path, tmp_path):
    from gtt.agent.rules import RuleBasedProvider
    s = CallSession("R010", db_path=db_path, log_dir=tmp_path, export_dir=tmp_path / "orders")
    a = Agent(s, RuleBasedProvider())
    a.start()
    fake = FakeSarvam(heard=["Aam naanthaan pesuren"])
    voice.voice_turn(a, wav_bytes(), "t.wav", "audio/wav", fake.client())
    assert b'name="mode"\r\n\r\ntranslit' in fake.requests[0].content
    fake2 = FakeSarvam()
    fake2.client().stt(b"x", "Tamil")
    assert b'name="mode"\r\n\r\ntranscribe' in fake2.requests[0].content


@pytest.mark.parametrize("heard,size", [
    ("Parasoot ainnooru ml pathu pack anuppunga", "500 ml"),          # Tamil, translit STT
    ("Parachute paanchsho M doshota pack pathan", "500 ml"),          # Bengali: "500 M" from STT
    ("Send ten packs of parachute five hundred millilitre", "500 ml"),
    ("Nihar do sau ml wala 5", "200 ml"),
    ("Saffola dhai sau grams", "250 g"),
])
def test_spoken_pack_sizes_and_stt_spellings_are_understood(heard, size):
    from gtt.orders.understand import _find_sizes, _norm
    t = _norm(heard)
    assert _find_sizes(t)[0] == size
    if "par" in heard.lower():
        assert "parachute" in t


def test_sau_alone_stays_a_quantity():
    from gtt.orders.understand import _find_sizes, _norm
    assert _find_sizes(_norm("sau pack bhejo"))[0] is None
