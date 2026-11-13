import os
import tempfile

_tmp_dir = tempfile.mkdtemp()
_db_path = os.path.join(_tmp_dir, "test_vocab.db")
os.environ["VOCAB_DATABASE_URL"] = f"sqlite:///{_db_path}"
os.environ["VOCAB_LLM_ENABLED"] = "false"

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

client = TestClient(app)
