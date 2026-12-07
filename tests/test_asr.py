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
