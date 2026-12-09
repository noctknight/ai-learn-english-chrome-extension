"""统一启动入口：挑端口 → 写 `~/.ai-english-coach/config.json` → 起 uvicorn。

三个平台共用这一份逻辑，`scripts/dev.sh` / `dev.ps1` / `service.sh` / `service.ps1`
都只是薄壳，避免「macOS 用 8000、Windows 用 8100、配置文件里又是另一个」这种撕裂。

    python -m app.serve                 # 用配置里的端口；没有就随机挑一个 10000+ 的空闲端口
    python -m app.serve --port 10020    # 指定端口（占用会直接报错）
    python -m app.serve --print-port    # 只打印最终端口，不启动（脚本里用）
"""
import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _prepare_cwd() -> None:
    """从计划任务 / launchd 启动时工作目录不一定是仓库根，先切回来。"""
    if (Path.cwd() / "app" / "main.py").exists():
        return
    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT))


def main(argv: list[str] | None = None) -> int:
    _prepare_cwd()
    from app.runtime_config import config_path, load, resolve_port

    parser = argparse.ArgumentParser(prog="python -m app.serve", description="启动本地后端")
    parser.add_argument("--port", type=int, default=None, help="显式端口；不给则读配置文件或随机挑")
    parser.add_argument("--host", default=None, help="监听地址，默认 127.0.0.1（只给本机用）")
    parser.add_argument("--reload", action="store_true", help="改代码自动重启（开发用）")
    parser.add_argument("--print-port", action="store_true", help="只打印端口，方便脚本释放端口")
    args = parser.parse_args(argv)

    env_port = os.environ.get("VOCAB_PORT", "").strip()
    explicit = args.port or (int(env_port) if env_port.isdigit() else None)
    host = args.host or os.environ.get("VOCAB_HOST", "").strip() or load().get("host") or "127.0.0.1"
    # 只给本机用：0.0.0.0 会把学习数据暴露到局域网，这里不提供这个选项
    if host not in ("127.0.0.1", "localhost"):
        host = "127.0.0.1"

    try:
        port, cfg = resolve_port(explicit, host=host, reuse_only=args.print_port)
    except RuntimeError as exc:
        print(f"[x] {exc}", file=sys.stderr)
        return 2

    if args.print_port:
        print(port)
        return 0

    print(f"配置文件：{config_path()}")
    print(f"服务地址：http://{host}:{port}")
    print("（插件会自动发现这个端口，不用手填；换端口删掉配置文件即可）")
    os.environ["VOCAB_RUNTIME_PORT"] = str(port)

    import uvicorn

    uvicorn.run(
        "app.main:app",
        host=host,
        port=port,
        reload=args.reload,
        log_level="info",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
