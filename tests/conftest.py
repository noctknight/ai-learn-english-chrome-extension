import os
import tempfile

_tmp_dir = tempfile.mkdtemp()
os.environ["VOCAB_DATABASE_URL"] = f"sqlite:///{os.path.join(_tmp_dir, 'test_vocab.db')}"
os.environ["VOCAB_DATA_DIR"] = _tmp_dir
os.environ["VOCAB_SUBTITLE_DIR"] = os.path.join(_tmp_dir, "subtitles")
# 测试默认不连真实大模型；需要 mock 的用例自行 monkeypatch
os.environ["VOCAB_LLM_BASE_URL"] = ""
os.environ["VOCAB_LLM_API_KEY"] = ""
os.environ["VOCAB_WORKER_ENABLED"] = "false"

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

client = TestClient(app)
