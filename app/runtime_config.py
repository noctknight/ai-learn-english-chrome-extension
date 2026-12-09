"""本地运行配置：`~/.ai-english-coach/config.json`。

为什么要这个文件：后端端口不再写死 8000（容易被别的服务占用，也没必要暴露习惯端口），
首次启动时在 10000 以上的高位区间里随机挑一个可用端口，写进用户主目录下的隐藏目录，
之后每次启动都复用它；插件那边扫描同一段区间自动发现，不需要用户手填。

- 目录 `~/.ai-english-coach/`（0700），文件 `config.json`（0600），只给当前用户读写；
- `VOCAB_CONFIG_DIR` 可以改目录（测试 / 便携版用）；
- `VOCAB_PORT_BAND=10000-10049` 可以改随机区间（插件自动发现扫的也是这段，改完要同步改插件）；
- 显式 `--port` / `VOCAB_PORT` 优先，但仍会写回配置，下次不带参数就用它。
"""
import json
import os
import random
import socket
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

APP_ID = "ai-english-coach"
DIR_NAME = ".ai-english-coach"
FILE_NAME = "config.json"
DEFAULT_BAND = (10000, 10049)
DEFAULT_HOST = "127.0.0.1"


def config_dir() -> Path:
    override = os.environ.get("VOCAB_CONFIG_DIR", "").strip()
    return Path(override).expanduser() if override else Path.home() / DIR_NAME


def config_path() -> Path:
    return config_dir() / FILE_NAME


def port_band() -> tuple[int, int]:
    raw = os.environ.get("VOCAB_PORT_BAND", "").strip()
    if not raw:
        return DEFAULT_BAND
    try:
        lo, hi = (int(x) for x in raw.replace("~", "-").split("-", 1))
    except ValueError:
        return DEFAULT_BAND
    lo, hi = max(1024, min(lo, hi)), min(65535, max(lo, hi))
    return lo, hi


def load() -> dict:
    path = config_path()
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save(patch: dict) -> dict:
    """原子写：先写同目录临时文件再 rename，断电/强杀也不会留下半个 JSON。"""
    cfg = load()
    cfg.update(patch)
    cfg["app"] = APP_ID
    cfg.setdefault("created_at", datetime.now().isoformat(timespec="seconds"))
    cfg["updated_at"] = datetime.now().isoformat(timespec="seconds")
    cfg["version"] = 1
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass  # Windows 不支持 POSIX 权限位，忽略
    tmp = path.with_name(f".{path.name}.tmp{os.getpid()}")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)
    return cfg


def port_free(port: int, host: str = DEFAULT_HOST) -> bool:
    """端口能不能给本进程用：先看有没有人在听（connect），再试着独占 bind。

    Windows 下 SO_REUSEADDR 语义和 Unix 不同，光 bind 有时会「成功」但实际冲突，
    所以两边都查一遍，宁可多花 1 毫秒。
    """
    if not (0 < port < 65536):
        return False
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.settimeout(0.15)
    try:
        if probe.connect_ex((host, port)) == 0:
            return False
    except OSError:
        pass
    finally:
        probe.close()
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if os.name == "nt":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind((host, port))
        sock.listen(1)
    except OSError:
        return False
    finally:
        sock.close()
    return True


def pick_port(host: str = DEFAULT_HOST) -> int:
    lo, hi = port_band()
    candidates = list(range(lo, hi + 1))
    random.shuffle(candidates)
    for port in candidates:
        if port_free(port, host):
            return port
    raise RuntimeError(
        f"{lo}-{hi} 全被占用了，换个区间再试：VOCAB_PORT_BAND=10100-10149，"
        "或显式指定 --port"
    )


def probe_service(port: int, host: str = DEFAULT_HOST, timeout: float = 0.6) -> bool:
    """端口上跑的是不是本项目的后端（看 /health 的 service 字段）。"""
    url = f"http://{host}:{port}/health"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        return data.get("service") == APP_ID
    except (urllib.error.URLError, OSError, ValueError, TimeoutError):
        return False


def resolve_port(
    explicit: int | None = None,
    host: str = DEFAULT_HOST,
    reuse_only: bool = False,
) -> tuple[int, dict]:
    """确定这次要监听的端口，并保证配置文件和它一致。

    优先级：显式参数 > 配置文件里上次用的 > 新的随机可用端口。
    显式端口被占用时直接报错，不偷偷换端口——否则用户按命令行里那个地址会连不上。

    `reuse_only=True` 是给 `--print-port` / 脚本查询用的：只读配置，绝不改端口。
    否则「服务正在跑 → 端口被自己占着 → 又挑一个新端口写回配置」会把好好的服务踢掉。
    """
    cfg = load()
    if explicit:
        if not port_free(explicit, host):
            raise RuntimeError(f"端口 {explicit} 已被占用，换一个或先停掉占用它的进程")
        port = explicit
        source = "explicit"
    elif cfg.get("port"):
        port = int(cfg["port"])
        if reuse_only:
            return port, cfg
        if port_free(port, host):
            source = "config"
        elif probe_service(port, host):
            raise RuntimeError(
                f"端口 {port} 上已经有本项目的后端在跑；要重启用 ./scripts/dev.sh 或 "
                f"./scripts/service.sh restart，想换端口就删掉 {config_path()}"
            )
        else:
            port = pick_port(host)
            source = "picked"
    else:
        port = pick_port(host)
        source = "picked"

    lo, hi = port_band()
    saved = save(
        {
            "host": host,
            "port": port,
            "api_base": f"http://{host}:{port}",
            "port_band": [lo, hi],
            "port_source": source,
        }
    )
    return port, saved
