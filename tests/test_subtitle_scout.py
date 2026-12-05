from app.subtitles import scout


def test_extract_bilingual_first_and_dedup():
    reply = """```json
{"candidates": [
  {"url": "https://a.example/x.srt", "lang": "en", "confidence": 0.9, "reason": "英文"},
  {"url": "https://b.example/y.srt", "lang": "ze", "confidence": 0.6, "reason": "中英双行"},
  {"url": "https://b.example/y.srt", "lang": "ze", "confidence": 0.9, "reason": "重复"}
]}
```"""
    out = scout.extract_candidates(reply)
    assert len(out) == 2
    assert out[0]["url"] == "https://b.example/y.srt"      # 双语优先
    assert out[1]["url"] == "https://a.example/x.srt"


def test_extract_rejects_unsafe_and_junk():
    reply = """{"candidates": [
      {"url": "file:///etc/passwd"},
      {"url": "http://127.0.0.1:8000/secret.srt"},
      {"url": "http://192.168.1.2/a.srt"},
      {"url": "magnet:?xt=urn:btih:abc"},
      {"url": "not a url"},
      {"url": "https://ok.example/f.srt", "lang": "en", "confidence": "high"},
      {"url": 5}
    ]}"""
    out = scout.extract_candidates(reply)
    assert [c["url"] for c in out] == ["https://ok.example/f.srt"]
    assert out[0]["confidence"] == 0.5                     # 解析不了给中位数，不崩


def test_extract_handles_plain_text_and_empty():
    assert scout.extract_candidates("抱歉，我没找到合适的字幕。") == []
    assert scout.extract_candidates("") == []
    assert scout.extract_candidates('```json\n{"candidates": []}\n```') == []


def test_candidates_capped():
    items = ",".join(
        '{"url": "https://e.example/%d.srt", "lang": "en", "confidence": 0.5}' % i for i in range(9)
    )
    out = scout.extract_candidates('{"candidates": [%s]}' % items)
    assert len(out) == scout.MAX_CANDIDATES


def test_disabled_without_agent_id(monkeypatch):
    monkeypatch.setattr(scout.settings, "subtitle_agent_id", "")
    assert scout.enabled() is False
    assert scout.find_candidates("疯狂动物城") == []


def _cues(pairs):
    return [{"index": i + 1, "start_ms": s, "end_ms": s + 2000, "english": en, "chinese": zh}
            for i, (s, en, zh) in enumerate(pairs)]


def test_merge_cues_aligns_by_start_time(tmp_path):
    from app.subtitles import service
    zh = _cues([(1000 * i, "", "中文%d" % i) for i in range(30)])
    en = _cues([(1000 * i, "line %d" % i, "") for i in range(30)])
    merged = service.merge_cues(zh, en)
    assert len(merged) == 30
    assert merged[0]["english"] == "line 0"
    assert merged[0]["chinese"] == "中文0"
    assert service._looks_bilingual(merged)

    out = service.write_srt(merged, tmp_path / "m.srt")
    parsed = service.parse_srt(out)
    assert parsed[3]["english"] == "line 3"
    assert parsed[3]["chinese"] == "中文3"
    assert parsed[10]["english"] == "line 10"


def test_merge_cues_rejects_mismatched_versions():
    from app.subtitles import service
    zh = _cues([(1000 * i, "", "中文%d" % i) for i in range(30)])
    en = _cues([(900000 + 9000 * i, "line %d" % i, "") for i in range(30)])
    assert service.merge_cues(zh, en) == []


def test_zip_payload_extracts_largest_srt(tmp_path):
    import io, zipfile
    from app.subtitles import service
    body = "1\n00:00:01,000 --> 00:00:02,000\nHello\n\n" * 3
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("readme.txt", "hi")
        zf.writestr("small.srt", "1\n00:00:01,000 --> 00:00:02,000\nHi\n")
        zf.writestr("big.srt", body)
    text = service._srt_from_zip(buf.getvalue()).decode()
    assert "-->" in text and text.count("Hello") == 3
