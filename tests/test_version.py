"""插件 / 后端版本对齐：/version 的字段与默认值。"""
from conftest import client

from app.config import settings


def test_version_endpoint_shape():
    data = client.get("/version").json()
    assert data["server_version"] == settings.app_version
    assert data["min_extension_version"] == settings.min_extension_version
    assert data["recommended_extension_version"] == settings.recommended_extension_version
    assert data["extensions_url"].startswith("chrome://extensions")


def test_manifest_version_matches_recommended():
    """两边版本号要一起改：插件 manifest 就是 recommended，落后于 min 会被直接拦。"""
    import json
    from pathlib import Path

    manifest = json.loads((Path(__file__).resolve().parent.parent / "extension" / "manifest.json").read_text())
    assert manifest["version"] == settings.recommended_extension_version
