#!/usr/bin/env python3
"""Chrome 插件端到端自测。

用 Playwright 起一个假的 iqiyi 页面（带可 seek 的静音音轨），加载 extension/，
验证整条链路：片名匹配 → 到点暂停 → 卡片展示 → 录音 → 上传评分 → 结果回显。

依赖（不写入项目 requirements）：
    pip install playwright && playwright install chromium

用法：
    python scripts/e2e_extension.py --plan-id 1 --api http://127.0.0.1:8000
"""
import argparse
import json
import sys
import tempfile
import urllib.request
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXT_DIR = ROOT / "extension"

HTML = """<!doctype html>
<html><head><meta charset="utf-8"><title>{title} 在线观看-高清完整版</title></head>
<body style="background:#111;color:#fff;font-family:sans-serif">
<h1>{title}</h1>
<video id="v" width="640" height="360" src="/media.wav" preload="auto" muted></video>
</body></html>"""


def http_json(url: str):
    with urllib.request.urlopen(url, timeout=15) as resp:
        return json.load(resp)


def make_silence(path: Path, seconds: int):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(b"\x00\x00" * 8000 * seconds)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://127.0.0.1:8000")
    ap.add_argument("--plan-id", type=int, default=1)
    ap.add_argument("--headed", action="store_true", help="显示浏览器窗口（默认新版无头，同样能加载扩展）")
    ap.add_argument("--page-title", default="", help="页面模拟的片名，默认用计划标题；可传中文名验证别名匹配")
    args = ap.parse_args()

    plan = http_json(f"{args.api}/plans/{args.plan_id}")
    items = plan["items"]
    if not items:
        print("计划没有句子，先调用 /plans/generate")
        return 1
    first = items[0]
    seek_to = (first["start_ms"] + 100) / 1000.0
    duration = int(max(seek_to + 30, first["end_ms"] / 1000.0 + 10))

    tmp = Path(tempfile.mkdtemp(prefix="aicoach-e2e-"))
    wav_path = tmp / "media.wav"
    make_silence(wav_path, duration)
    wav_bytes = wav_path.read_bytes()
    page_html = HTML.format(title=args.page_title or plan["title"])

    from playwright.sync_api import sync_playwright

    ok = True

    def check(name, cond, detail=""):
        nonlocal ok
        ok = ok and bool(cond)
        print(("PASS " if cond else "FAIL ") + name + (f"  {detail}" if detail else ""))

    def shadow(page, expr):
        return page.evaluate(
            "e => { const r = document.getElementById('ai-english-coach-root');"
            " return r && r.shadowRoot ? eval(e) : null; }",
            expr,
        )

    def handler(route):
        req = route.request
        if req.url.endswith(".wav"):
            rng = req.headers.get("range")
            if rng:
                s, _, e = rng.replace("bytes=", "").partition("-")
                start = int(s)
                end = int(e) if e else len(wav_bytes) - 1
                part = wav_bytes[start:end + 1]
                route.fulfill(status=206, body=part, content_type="audio/wav",
                              headers={"Content-Range": f"bytes {start}-{end}/{len(wav_bytes)}",
                                       "Accept-Ranges": "bytes",
                                       "Content-Length": str(len(part))})
            else:
                route.fulfill(status=200, body=wav_bytes, content_type="audio/wav",
                              headers={"Accept-Ranges": "bytes",
                                       "Content-Length": str(len(wav_bytes))})
        else:
            route.fulfill(status=200, content_type="text/html; charset=utf-8", body=page_html)

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            str(tmp / "profile"),
            channel="chromium",          # 用完整 chromium 的新版无头，扩展才会加载
            headless=not args.headed,
            args=[f"--disable-extensions-except={EXT_DIR}", f"--load-extension={EXT_DIR}",
                  "--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream",
                  "--autoplay-policy=no-user-gesture-required"],
            viewport={"width": 1280, "height": 800},
        )
        page = ctx.new_page()
        page.route("https://www.iqiyi.com/**", handler)
        page.goto("https://www.iqiyi.com/v_test.html")
        page.wait_for_timeout(5000)

        bar = shadow(page, "r.shadowRoot.getElementById('status').textContent") or ""
        check("片名匹配并创建会话", plan["title"] in bar and f"{len(items)} 句" in bar, bar)

        page.evaluate("const v=document.getElementById('v'); v.pause();"
                      f"v.currentTime={seek_to};")
        page.wait_for_timeout(1200)
        card = shadow(page, "r.shadowRoot.getElementById('card').className") or ""
        en = shadow(page, "r.shadowRoot.getElementById('en').innerText") or ""
        paused = page.evaluate("document.getElementById('v').paused")
        check("到点暂停并弹出卡片", "show" in card and paused, f"paused={paused}")
        check("展示目标英文", en.strip() == first["english"].strip(), en[:60])

        shadow(page, "r.shadowRoot.getElementById('record').click()")
        page.wait_for_timeout(2000)
        rec_label = shadow(page, "r.shadowRoot.getElementById('record').textContent")
        check("录音中按钮切换", rec_label == "停止并提交", rec_label)

        shadow(page, "r.shadowRoot.getElementById('record').click()")
        result = ""
        for _ in range(90):
            page.wait_for_timeout(2000)
            result = shadow(page, "r.shadowRoot.getElementById('result').innerText") or ""
            if result and "正在录音" not in result and "评分中" not in result:
                break
        check("评分结果回显", "分数" in result, result.replace("\n", " | ")[:120])

        page.screenshot(path=str(ROOT / "data" / "e2e_extension.png"))
        ctx.close()

    print("\n截图：", ROOT / "data" / "e2e_extension.png")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
