"""运行配置：首次启动随机挑 10000+ 的空闲端口并落盘，之后复用。"""
import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from app import runtime_config as rc
from conftest import client


def _fake_service(port: int) -> HTTPServer:
    """假装是本项目后端在跑（/health 带 service 字段）。"""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            body = json.dumps({"status": "ok", "service": "ai-english-coach", "port": port}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):  # 别往测试输出里刷访问日志
            pass

    srv = HTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def _occupy(port: int) -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", port))
    sock.listen(1)
    return sock


def test_pick_port_in_band_and_listenable(tmp_path, monkeypatch):
    monkeypatch.setenv("VOCAB_CONFIG_DIR", str(tmp_path / "cfg"))
    port = rc.pick_port()
    assert 10000 <= port <= 10049
    assert rc.port_free(port)
    assert not rc.config_path().exists(), "只挑端口不应该写文件"


def test_port_is_saved_and_reused(tmp_path, monkeypatch):
    monkeypatch.setenv("VOCAB_CONFIG_DIR", str(tmp_path / "cfg"))
    port, cfg = rc.resolve_port()
    assert cfg["port"] == port and cfg["port_source"] == "picked"
    assert rc.config_path().exists()
    assert json.loads(rc.config_path().read_text())["port"] == port

    again, cfg2 = rc.resolve_port()
    assert again == port, "第二次启动必须复用配置文件里的端口"
    assert cfg2["port_source"] == "config"


def test_busy_saved_port_is_replaced(tmp_path, monkeypatch):
    monkeypatch.setenv("VOCAB_CONFIG_DIR", str(tmp_path / "cfg"))
    port, _ = rc.resolve_port()
    sock = _occupy(port)
    try:
        new_port, cfg = rc.resolve_port()
    finally:
        sock.close()
    assert new_port != port
    assert 10000 <= new_port <= 10049
    assert cfg["port_source"] == "picked"
    assert rc.load()["port"] == new_port


def test_explicit_busy_port_fails_loudly(tmp_path, monkeypatch):
    monkeypatch.setenv("VOCAB_CONFIG_DIR", str(tmp_path / "cfg"))
    port, _ = rc.resolve_port()
    sock = _occupy(port)
    try:
        with pytest.raises(RuntimeError, match="已被占用"):
            rc.resolve_port(explicit=port)
    finally:
        sock.close()


def test_band_env_override(tmp_path, monkeypatch):
    monkeypatch.setenv("VOCAB_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("VOCAB_PORT_BAND", "10700-10709")
    port, _ = rc.resolve_port()
    assert 10700 <= port <= 10709


def test_print_port_never_moves_running_service(tmp_path, monkeypatch):
    monkeypatch.setenv("VOCAB_CONFIG_DIR", str(tmp_path / "cfg"))
    port, _ = rc.resolve_port()
    before = rc.config_path().read_text()
    srv = _fake_service(port)
    try:
        assert rc.resolve_port(reuse_only=True)[0] == port
    finally:
        srv.shutdown()
        srv.server_close()
    assert rc.config_path().read_text() == before, "--print-port 不能改写配置"


def test_second_launch_on_running_service_fails(tmp_path, monkeypatch):
    monkeypatch.setenv("VOCAB_CONFIG_DIR", str(tmp_path / "cfg"))
    port, _ = rc.resolve_port()
    srv = _fake_service(port)
    try:
        with pytest.raises(RuntimeError, match="已经有本项目的后端在跑"):
            rc.resolve_port()
    finally:
        srv.shutdown()
        srv.server_close()
    assert rc.load()["port"] == port


def test_health_exposes_service_id():
    body = client.get("/health").json()
    assert body["service"] == "ai-english-coach"
    assert "port" in body
