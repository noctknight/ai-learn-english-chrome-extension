"""flash ASR 客户端：响应解析与请求成败（httpx 打桩）。"""
import pytest

from app.subtitles import asr


PAYLOAD = {
    "audio_info": {"duration": 2499},
    "result": {
        "text": "hello world",
        "utterances": [
            {
                "start_time": 100,
                "end_time": 900,
                "text": "hello world",
                "words": [
                    {"text": "hello", "start_time": 100, "end_time": 450},
                    {"text": "world", "start_time": 460, "end_time": 900},
                    {"text": "", "start_time": 0, "end_time": 0},
                ],
            }
        ],
    },
}


def test_parse_response():
    out = asr.parse_response(PAYLOAD)
    assert out.duration_ms == 2499
    assert [w.text for w in out.words] == ["hello", "world"]
    assert out.words[1].end_ms == 900
    assert asr.parse_response({}) == asr.ASRResult(words=[], duration_ms=0, raw_text="")


class _FakeResponse:
    def __init__(self, status, message, payload=None):
        self.headers = {
            "X-Api-Status-Code": status,
            "X-Api-Message": message,
            "X-Tt-Logid": "log-1",
        }
        self._payload = payload or {}
        self.text = message

    def json(self):
        return self._payload


class _FakeClient:
    def __init__(self, response):
        self._response = response

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def post(self, url, headers=None, json=None):
        self.url, self.headers, self.json = url, headers, json
        return self._response


def test_transcribe_success(monkeypatch):
    monkeypatch.setattr(asr.settings, "speech_api_key", "key-123", raising=False)
    fake = _FakeResponse("20000000", "OK", PAYLOAD)
    client = _FakeClient(fake)
    monkeypatch.setattr(asr.httpx, "Client", lambda *a, **k: client)
    out = asr.transcribe(b"audio-bytes")
    assert [w.text for w in out.words] == ["hello", "world"]
    assert client.headers["X-Api-Key"] == "key-123"
    assert client.url.endswith("/api/v3/auc/bigmodel/recognize/flash")


def test_transcribe_failure(monkeypatch):
    monkeypatch.setattr(asr.settings, "speech_api_key", "key-123", raising=False)
    fake = _FakeResponse("20000003", "静音音频")
    monkeypatch.setattr(asr.httpx, "Client", lambda *a, **k: _FakeClient(fake))
    with pytest.raises(asr.ASRError, match="20000003"):
        asr.transcribe(b"audio-bytes")


def test_transcribe_requires_config(monkeypatch):
    monkeypatch.setattr(asr.settings, "speech_api_key", "", raising=False)
    monkeypatch.setattr(asr.settings, "speech_app_id", "", raising=False)
    with pytest.raises(asr.ASRError, match="未配置"):
        asr.transcribe(b"audio-bytes")


def test_resolve_engine_prefers_whisper_then_ark(monkeypatch):
    monkeypatch.setattr(asr, "whisper_available", lambda: True)
    assert asr.resolve_engine("auto") == "whisper"
    monkeypatch.setattr(asr, "whisper_available", lambda: False)
    monkeypatch.setattr(asr.settings, "llm_api_key", "sk-x", raising=False)
    monkeypatch.setattr(asr.settings, "llm_base_url", "http://ark.local", raising=False)
    assert asr.resolve_engine("auto") == "ark"
    monkeypatch.setattr(asr.settings, "llm_api_key", "", raising=False)
    monkeypatch.setattr(asr.settings, "llm_base_url", "", raising=False)
    monkeypatch.setattr(asr.settings, "speech_api_key", "key", raising=False)
    assert asr.resolve_engine("auto") == "volc"
    monkeypatch.setattr(asr.settings, "speech_api_key", "", raising=False)
    with pytest.raises(asr.ASRError, match="没有可用的语音识别引擎"):
        asr.resolve_engine("auto")
    # 显式指定就不再自动挑
    assert asr.resolve_engine("ark") == "ark"


def test_speech_segments_merges_and_splits(monkeypatch):
    import subprocess

    stderr_bytes = b"""ffmpeg version 7
  Duration: 00:01:30.00, start: 0.000000, bitrate: 768 kb/s
[silencedetect @ 0x1] silence_start: 5.0
[silencedetect @ 0x1] silence_end: 5.2 | silence_duration: 0.2
[silencedetect @ 0x1] silence_start: 9.0
[silencedetect @ 0x1] silence_end: 9.2 | silence_duration: 0.2
[silencedetect @ 0x1] silence_start: 13.0
[silencedetect @ 0x1] silence_end: 13.2 | silence_duration: 0.2
[silencedetect @ 0x1] silence_start: 30.0
[silencedetect @ 0x1] silence_end: 32.0 | silence_duration: 2.0
"""

    class _P:
        returncode = 0
        stdout = b""
        stderr = stderr_bytes

    monkeypatch.setattr(subprocess, "run", lambda *a, **k: _P())
    segs = asr.speech_segments(b"wav", max_seconds=20.0, min_seconds=1.0)
    # 0-5 / 5.2-9 / 9.2-13 间隙很小，合并成 0-13；后面的长段按 20 秒切开
    assert segs[0] == (0.0, 13.0)
    assert segs[1] == (13.2, 30.0)
    assert all(hi - lo <= 20.0 + 1e-6 for lo, hi in segs)
    assert segs[-1][1] == 90.0
