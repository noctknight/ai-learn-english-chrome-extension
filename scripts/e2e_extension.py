#!/usr/bin/env python3
"""Chrome 插件端到端自测。

用 Playwright 起一个假的 iqiyi 页面（带可 seek 的静音音轨），加载 extension/，验证：
画像读取 → 计划匹配/新建 → 右侧面板布局 → 到点暂停 → 卡片 → 录音 → 评分 → 历史。

依赖（不写入项目 requirements）：
    pip install playwright && playwright install chromium

用法：
    python scripts/e2e_extension.py --movie 疯狂动物城
"""
import argparse
import json
import sys
import tempfile
import urllib.parse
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
    with urllib.request.urlopen(url, timeout=30) as resp:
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
    ap.add_argument("--movie", default="疯狂动物城", help="后端片名，用于取计划")
    ap.add_argument("--page-title", default="", help="页面显示的片名，默认同 --movie")
    ap.add_argument("--headed", action="store_true", help="显示浏览器窗口（默认新版无头，同样能加载扩展）")
    ap.add_argument("--full", action="store_true", help="跑完整语音流程与评分（慢，约 2 分钟）")
    args = ap.parse_args()

    page_title = args.page_title or args.movie
    info = http_json(f"{args.api}/plans/next?title={urllib.parse.quote(page_title)}")
    plan_id = info.get("plan_id")
    if not plan_id:
        print("没有可用计划：", info)
        return 1
    plan = http_json(f"{args.api}/plans/{plan_id}")
    items = plan["items"]
    if not items:
        print("计划没有句子")
        return 1

    pending = [i for i in items if not i.get("done")]
    first = (pending or items)[0]
    # 句尾暂停：seek 到句首前一点再播放，验证整句放完（到句尾）才停
    seek_to = max((first["start_ms"] - 1500) / 1000.0, 0.0)
    # 今天这一段按「20 分钟」算：窗口要从 first.start_ms 一直覆盖到 +20 分钟，
    # 收尾断言要能播到窗口末尾，所以假视频得比窗口长一点
    watch_minutes = 20
    window_start = first["start_ms"]
    window_end = window_start + watch_minutes * 60_000
    duration = int(max(seek_to + 30, first["end_ms"] / 1000.0 + 10, window_end / 1000.0 + 20))

    tmp = Path(tempfile.mkdtemp(prefix="aicoach-e2e-"))
    wav_path = tmp / "media.wav"
    make_silence(wav_path, duration)
    wav_bytes = wav_path.read_bytes()
    page_html = HTML.format(title=page_title)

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
            channel="chromium",          # 完整 chromium 的新版无头才加载扩展
            headless=not args.headed,
            args=[f"--disable-extensions-except={EXT_DIR}", f"--load-extension={EXT_DIR}",
                  "--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream",
                  "--autoplay-policy=no-user-gesture-required"],
            viewport={"width": 1280, "height": 800},
        )
        # 插件默认连 8000；自测可能跑在别的端口，先把 apiBase 写进扩展 storage
        worker = ctx.service_workers[0] if ctx.service_workers else None
        if worker is None:
            try:
                worker = ctx.wait_for_event("serviceworker", timeout=15000)
            except Exception:
                worker = None
        if worker is not None:
            worker.evaluate(f"() => chrome.storage.sync.set({{ apiBase: '{args.api}' }})")
            got = worker.evaluate("() => new Promise(r => chrome.storage.sync.get('apiBase', v => r(v.apiBase)))")
            print(f"DEBUG apiBase={got}")

        page = ctx.new_page()
        page.route("https://www.iqiyi.com/**", handler)
        page.goto("https://www.iqiyi.com/v_test.html")
        page.wait_for_timeout(800)
        vis = shadow(page, "getComputedStyle(r.shadowRoot.getElementById('shell')).visibility")
        check("视频出画面前不显示控制台", vis == "hidden", f"visibility={vis}")

        # 首次使用（这个 chrome profile 没有存过档案）：应弹出设置卡片，必须建完才能继续
        # 首次档案请求要走一次后端，轮询等卡片出现
        try:
            page.wait_for_function(
                "() => { const h = document.getElementById('ai-english-coach-root');"
                " if (!h || !h.shadowRoot) return false;"
                " const g = h.shadowRoot.getElementById('gate');"
                " return !!g && getComputedStyle(g).display !== 'none'; }",
                timeout=15000)
        except Exception:
            pass
        gate = shadow(page, "getComputedStyle(r.shadowRoot.getElementById('gate')).display")
        check("首次使用弹出档案设置卡片", gate != "none", f"display={gate}")
        if gate != "none":
            page.evaluate(
                "() => { const s = document.getElementById('ai-english-coach-root').shadowRoot;"
                " s.getElementById('pName').value = 'E2E小朋友';"
                " s.getElementById('pAge').value = '8';"
                " s.getElementById('gateSubmit').click(); }"
            )
            page.wait_for_timeout(2500)
            gate = shadow(page, "getComputedStyle(r.shadowRoot.getElementById('gate')).display")
            check("建完档案后设置卡片收起", gate == "none", f"display={gate}")
            sub_now = shadow(page, "r.shadowRoot.getElementById('sub').textContent") or ""
            check("面板显示当前学习者", "E2E小朋友" in sub_now, sub_now.strip()[:40])

        # 每进一个播放页都要问一次：谁学 + 今天看多久
        try:
            page.wait_for_function(
                "() => { const h = document.getElementById('ai-english-coach-root');"
                " if (!h || !h.shadowRoot) return false;"
                " const g = h.shadowRoot.getElementById('startGate');"
                " return !!g && getComputedStyle(g).display !== 'none'; }",
                timeout=20000)
        except Exception:
            pass
        start_disp = shadow(page, "getComputedStyle(r.shadowRoot.getElementById('startGate')).display")
        start_line = shadow(page, "r.shadowRoot.getElementById('startLine').textContent") or ""
        check("每次进片弹出今日时长配置", start_disp != "none", f"display={start_disp}")
        check("配置卡显示上次学到哪", "上次学到" in start_line, start_line.strip()[:60])
        if start_disp != "none":
            page.evaluate(
                "() => { const s = document.getElementById('ai-english-coach-root').shadowRoot;"
                f" s.querySelector('#startDurs button[data-min=\"{watch_minutes}\"]').click();"
                " s.getElementById('startGo').click(); }"
            )
            page.wait_for_timeout(1500)
        start_disp = shadow(page, "getComputedStyle(r.shadowRoot.getElementById('startGate')).display")
        check("选完时长配置卡收起", start_disp == "none", f"display={start_disp}")

        win_chip = ""
        for _ in range(20):
            page.wait_for_timeout(250)
            win_chip = shadow(page, "r.shadowRoot.getElementById('sub').textContent") or ""
            if "今天" in win_chip:
                break
        check("面板显示今天这一段的时间窗", "今天" in win_chip and "–" in win_chip,
              win_chip.strip()[:70])

        # 续播：进度条被挪到上次没学完的那句
        cur = 0.0
        for _ in range(20):
            page.wait_for_timeout(250)
            cur = page.evaluate("document.getElementById('v').currentTime") or 0.0
            if abs(cur - window_start / 1000.0) < 5:
                break
        check("自动续播到上次学到的位置", abs(cur - window_start / 1000.0) < 5,
              f"{cur:.1f}s / 上次 {window_start/1000:.1f}s")

        # 到家长设的时长上限：自动暂停 + 弹收尾卡（这时还没有学习卡，不会被挡住）
        page.evaluate("const v=document.getElementById('v');"
                      f"v.currentTime={(window_end / 1000.0) - 3}; v.play();")
        end_disp = "none"
        for _ in range(30):
            page.wait_for_timeout(500)
            end_disp = shadow(page, "getComputedStyle(r.shadowRoot.getElementById('endGate')).display") or "none"
            if end_disp != "none":
                break
        paused_end = page.evaluate("document.getElementById('v').paused")
        check("到今日时长自动暂停并收尾", end_disp != "none" and paused_end,
              f"display={end_disp} paused={paused_end}")
        if end_disp != "none":
            page.evaluate("document.getElementById('ai-english-coach-root').shadowRoot"
                          ".getElementById('endMore').click()")
            page.wait_for_timeout(1200)
            end_disp = shadow(page, "getComputedStyle(r.shadowRoot.getElementById('endGate')).display")
            chip_after = shadow(page, "r.shadowRoot.getElementById('sub').textContent") or ""
            check("再看 15 分钟能延长时间窗", end_disp == "none" and "–" in chip_after,
                  chip_after.strip()[:70])

        # 回到第一句继续跑学习流程
        page.evaluate("const v=document.getElementById('v');"
                      f"v.currentTime={seek_to}; v.play();")
        page.wait_for_timeout(3000)

        title = shadow(page, "r.shadowRoot.getElementById('title').textContent") or ""
        sub = shadow(page, "r.shadowRoot.getElementById('sub').textContent") or ""
        check("读取画像并创建会话", plan["title"] in title and f"{len(items)}" in title,
              f"{title} | {sub.replace(chr(10), ' ')}")

        next_items = shadow(page, "r.shadowRoot.querySelectorAll('#next li').length") or 0
        check("显示下一步计划", next_items > 0, f"{next_items} 条")

        # 先短播一下（30s 处无学习点），验证“出画面后才展示、且一步到位”
        page.evaluate("const v=document.getElementById('v'); v.currentTime=30; v.play();")
        page.wait_for_timeout(1200)
        page.evaluate("document.getElementById('v').pause()")
        page.wait_for_timeout(400)
        vis = shadow(page, "getComputedStyle(r.shadowRoot.getElementById('shell')).visibility")
        box = shadow(page, "JSON.stringify(r.shadowRoot.getElementById('shell').getBoundingClientRect())")
        rect = json.loads(box) if box else {}
        check("视频开始播放后才展示控制台", vis == "visible", f"visibility={vis}")
        check("面板占满右侧区域", rect.get("width", 0) >= 340 and rect.get("x", 0) > 300,
              f"x={round(rect.get('x', 0))} w={round(rect.get('width', 0))}")

        vw = page.evaluate("window.innerWidth") or 0
        vbox = json.loads(page.evaluate(
            "JSON.stringify(document.getElementById('v').getBoundingClientRect())"))
        room = rect.get("x", 0) - vbox.get("width", 0)
        check("画面缩到左侧、与面板互不遮挡", vbox.get("width", 0) <= vw - rect.get("width", 0) - 12,
              f"video={round(vbox.get('width', 0))} panel={round(rect.get('width', 0))} 间隙={round(room)}")

        js = "e => document.getElementById('ai-english-coach-root').shadowRoot"
        page.evaluate(js + ".getElementById('toggle').click()")
        page.wait_for_timeout(400)
        shell_cls = shadow(page, "r.shadowRoot.getElementById('shell').className") or ""
        bubble_cls = shadow(page, "r.shadowRoot.getElementById('bubble').className") or ""
        check("收起后出现悬浮球", "closed" in shell_cls and "show" in bubble_cls,
              f"shell={shell_cls} bubble={bubble_cls}")
        page.screenshot(path=str(ROOT / "data" / "e2e_collapsed.png"))
        page.evaluate(js + ".getElementById('bubble').click()")
        page.wait_for_timeout(400)
        shell_cls = shadow(page, "r.shadowRoot.getElementById('shell').className") or ""
        check("点悬浮球能展开", "closed" not in shell_cls, shell_cls)

        # 字幕偏移控件：点一次延后 0.5s，值要跟着变
        off_before = shadow(page, "r.shadowRoot.getElementById('offVal').textContent") or ""
        page.evaluate(js + ".getElementById('offFwd').click()")
        page.wait_for_timeout(300)
        off_after = shadow(page, "r.shadowRoot.getElementById('offVal').textContent") or ""
        check("字幕偏移可调", off_before != off_after and off_after.strip().endswith("s"),
              f"{off_before} -> {off_after}")
        page.evaluate(js + ".getElementById('offBack').click()")   # 归零，别影响后面断言

        page.evaluate(js + ".getElementById('toggle').click()")
        page.wait_for_timeout(300)
        page.evaluate("const v=document.getElementById('v');"
                      f"v.currentTime={seek_to}; v.play();")
        card = ""
        for _ in range(60):
            page.wait_for_timeout(250)
            card = shadow(page, "r.shadowRoot.getElementById('card').className") or ""
            if "hidden" not in card:
                break
        dbg = page.evaluate(
            "JSON.parse(document.getElementById('ai-english-coach-root').dataset.debug || '{}')")
        print("DEBUG", json.dumps(dbg, ensure_ascii=False)[:600])
        en = shadow(page, "r.shadowRoot.getElementById('en').innerText") or ""
        paused = page.evaluate("document.getElementById('v').paused")
        stopped_at = (page.evaluate("document.getElementById('v').currentTime") or 0) * 1000
        check("整句放完才暂停", paused and abs(stopped_at - first["end_ms"]) <= 900,
              f"停在 {stopped_at/1000:.1f}s / 句尾 {first['end_ms']/1000:.1f}s")
        shell_cls = shadow(page, "r.shadowRoot.getElementById('shell').className") or ""
        check("到学习点自动展开", "closed" not in shell_cls, shell_cls)
        status = shadow(page, "r.shadowRoot.getElementById('status').textContent") or ""
        check("展示目标英文", en.strip() == first["english"].strip(), en[:60])
        check("自动进入语音流程", any(k in status for k in ("暂停", "准备", "听", "单词", "跟我读")), status)

        hist_before = shadow(page, "r.shadowRoot.querySelectorAll('#history li').length") or 0
        check("显示历史学习记录", hist_before > 0, f"{hist_before} 条")

        badges, grammar = "", ""
        for _ in range(12):
            page.wait_for_timeout(1000)
            badges = shadow(page, "r.shadowRoot.getElementById('badges').innerText") or ""
            grammar = shadow(page, "r.shadowRoot.getElementById('grammar').innerText") or ""
            if badges.strip():
                break
        check("显示难度分级与学习要点", bool(badges.strip()), badges.replace("\n", " ")[:80])
        check("显示语法点", bool(grammar.strip()), grammar.replace("\n", " ")[:60])

        if args.full:
            # 假麦克风是静音，正常会走「无效跟读」分支：要么出评分，要么提示重录，两者都算通过
            tag, status_txt = "", ""
            for _ in range(60):
                page.wait_for_timeout(2000)
                tag = shadow(page, "r.shadowRoot.getElementById('scoreTag').textContent") or ""
                status_txt = shadow(page, "r.shadowRoot.getElementById('status').textContent") or ""
                if tag.strip() or any(k in status_txt for k in ("没听清", "杂音", "才刚开始", "没听到声音", "没念完")):
                    break
            score = shadow(page, "r.shadowRoot.getElementById('scoreNum').textContent") or ""
            feedback = shadow(page, "r.shadowRoot.getElementById('feedback').textContent") or ""
            if tag.strip():
                check("评分结果回显", True, f"{score} 分 · {tag} · {feedback[:50]}")
            else:
                check("无效跟读被拦截（静音假麦克风）", bool(status_txt.strip()), status_txt)

        page.screenshot(path=str(ROOT / "data" / "e2e_extension.png"))
        ctx.close()

    print("\n截图：", ROOT / "data" / "e2e_extension.png")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
