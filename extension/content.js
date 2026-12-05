// 爱奇艺页面注入：读学习记录判断水平 -> 匹配/新建计划 -> 到时暂停 -> 右侧大面板跟读评分
(() => {
  const HOST = location.host;
  if (!HOST.includes("iqiyi.com")) return;
  if (window.__aiEnglishCoachLoaded) return;
  window.__aiEnglishCoachLoaded = true;

  const state = {
    enabled: true,
    plan: null,
    profile: null,
    sessionId: null,
    items: [],
    activeItem: null,
    triggered: new Set(),
    video: null,
    recording: false,
    history: [],
    note: "",
  };

  const send = (msg) => new Promise((resolve) => chrome.runtime.sendMessage(msg, resolve));

  function guessTitle() {
    const h1 = document.querySelector("h1");
    if (h1 && h1.innerText.trim()) return h1.innerText.trim();
    const og = document.querySelector('meta[property="og:title"]');
    if (og) return og.content.replace(/[-_].*$/, "").trim();
    const raw = document.title || "";
    return raw.split(/[-_|]/)[0].replace(/在线观看|高清|完整版/g, "").trim();
  }

  function findVideo() {
    if (state.video && document.contains(state.video)) return state.video;
    const v = document.querySelector("video");
    state.video = v || null;
    return state.video;
  }

  const fmt = (ms) => {
    const s = Math.max(0, Math.round(ms / 1000));
    return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
  };

  // ---------- UI ----------
  const host = document.createElement("div");
  host.id = "ai-english-coach-root";
  const shadow = host.attachShadow({ mode: "open" });
  shadow.innerHTML = `
    <style>
      :host { all: initial; }
      .shell {
        position: fixed; top: 12px; bottom: 12px; z-index: 2147483600;
        box-sizing: border-box; left: auto; right: auto;
        display: flex; flex-direction: column; gap: 12px; padding: 18px 18px 14px;
        background: rgba(9, 13, 24, .95); color: #fff; border-radius: 18px;
        font: 14px/1.6 -apple-system, "PingFang SC", sans-serif;
        box-shadow: 0 16px 48px rgba(0,0,0,.5); border: 1px solid rgba(255,255,255,.08);
        backdrop-filter: blur(10px); overflow: hidden;
      }
      .shell.closed { display: none; }
      .head { display: flex; align-items: flex-start; gap: 10px; }
      .head .meta { flex: 1; min-width: 0; }
      .title { font-size: 15px; font-weight: 700; letter-spacing: .01em;
        white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
      .sub { font-size: 12px; color: #8fa4c4; margin-top: 3px; line-height: 1.5; }
      .chip { font-size: 11px; padding: 2px 8px; border-radius: 999px;
        background: #1b2740; color: #9ecbff; margin-right: 6px; }
      .head button { all: unset; cursor: pointer; color: #8fa4c4; font-size: 12px; padding: 2px 4px; }
      .body { flex: 1; overflow-y: auto; display: flex; flex-direction: column; gap: 16px; padding-right: 4px; }
      .card { background: linear-gradient(180deg, rgba(30,42,68,.85), rgba(20,28,46,.85));
        border: 1px solid rgba(255,255,255,.07); border-radius: 14px; padding: 18px 18px 14px; }
      .card.hidden { display: none; }
      .tag { font-size: 11px; color: #8ab4f8; letter-spacing: .1em; text-transform: uppercase; }
      .en { font-size: 27px; font-weight: 650; margin: 10px 0; line-height: 1.38; }
      .en mark { background: #ffd666; color: #14181f; border-radius: 5px; padding: 0 4px; }
      .zh { color: #b8c4d9; font-size: 15px; }
      .words { margin-top: 12px; display: flex; flex-wrap: wrap; gap: 8px; }
      .words span { background: #1e2a44; border-radius: 999px; padding: 3px 11px; font-size: 12px; color: #cfe0ff; }
      .actions { margin-top: 16px; display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
      .actions button { border: none; border-radius: 11px; padding: 12px 20px; font-size: 15px;
        cursor: pointer; font-family: inherit; font-weight: 600; }
      .primary { background: #3b82f6; color: #fff; }
      .primary:hover { background: #2f74e8; }
      .primary:disabled { background: #33456b; cursor: default; }
      .ghost { background: #1e2a44; color: #cfe0ff; }
      .result { margin-top: 12px; font-size: 13px; color: #cfe0ff; white-space: pre-wrap; line-height: 1.65; }
      .result.pass { color: #7ee2a8; }
      .result.fail { color: #ffb3b3; }
      .result.recording { color: #ff8a8a; }
      .idle { color: #8fa4c4; font-size: 13px; text-align: center; padding: 22px 8px;
        border: 1px dashed rgba(255,255,255,.14); border-radius: 12px; }
      .idle.hidden { display: none; }
      .block h4 { margin: 0 0 8px; font-size: 12px; color: #7d90ad; font-weight: 600;
        letter-spacing: .08em; display: flex; justify-content: space-between; }
      .block h4 em { font-style: normal; color: #5f7393; letter-spacing: 0; }
      .list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 7px; }
      .list li { background: rgba(255,255,255,.035); border-radius: 9px; padding: 8px 10px;
        font-size: 12.5px; color: #c6d3e6; display: flex; gap: 8px; align-items: baseline; }
      .list li .t { color: #7f93b3; font-variant-numeric: tabular-nums; flex: none; min-width: 40px; }
      .list li .txt { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
      .list li .sc { flex: none; font-variant-numeric: tabular-nums; font-weight: 700; }
      .list li .sc.pass { color: #7ee2a8; }
      .list li .sc.fail { color: #ffb3b3; }
      .list .empty { color: #5f7393; font-size: 12px; background: none; padding: 2px; }
    </style>
    <div class="shell" id="shell">
      <div class="head">
        <div class="meta">
          <div class="title" id="title">跟读教练</div>
          <div class="sub" id="sub">正在读取你的学习记录…</div>
        </div>
        <button id="toggle">收起</button>
      </div>
      <div class="body">
        <div class="idle" id="idle">播放到学习点时会自动暂停</div>
        <div class="card hidden" id="card">
          <div class="tag" id="progress"></div>
          <div class="en" id="en"></div>
          <div class="zh" id="zh"></div>
          <div class="words" id="words"></div>
          <div class="actions">
            <button class="primary" id="record">开始跟读</button>
            <button class="ghost" id="replay">重听</button>
            <button class="ghost" id="skip">跳过</button>
          </div>
          <div class="result" id="result"></div>
        </div>
        <div class="block">
          <h4>下一步 <em id="nextCount"></em></h4>
          <ul class="list" id="next"></ul>
        </div>
        <div class="block">
          <h4>学习记录 <em id="todayStat"></em></h4>
          <ul class="list" id="history"></ul>
        </div>
      </div>
    </div>
  `;
  document.documentElement.appendChild(host);

  const $ = (id) => shadow.getElementById(id);

  // ---------- 位置：占满视频右侧 ----------
  function layout() {
    const vw = window.innerWidth;
    const v = findVideo();
    let left = vw - 400;
    if (v) {
      const r = v.getBoundingClientRect();
      const right = Math.min(r.right, vw);
      if (right >= vw - 80) left = Math.round(vw * 0.65);   // 视频铺满全屏：覆盖右侧 35%
      else if (right > vw * 0.45) left = right + 12;        // 占满视频右侧的空白区
    }
    const width = Math.max(340, Math.min(vw - left - 12, 720));
    const maxLeft = Math.max(0, vw - width - 12);
    $("shell").style.width = width + "px";
    $("shell").style.left = Math.min(Math.max(0, left), maxLeft) + "px";
  }
  window.addEventListener("resize", layout);
  setInterval(layout, 2000);

  $("toggle").addEventListener("click", () => {
    const shell = $("shell");
    const closed = shell.classList.toggle("closed");
    $("toggle").textContent = closed ? "展开" : "收起";
  });

  // ---------- 渲染 ----------
  function renderHeader() {
    const p = state.profile;
    const done = state.items.filter((i) => i.done).length;
    const total = state.items.length;
    $("title").textContent =
      `${state.plan?.title || "跟读教练"}${total ? ` · ${done}/${total} 句` : ""}`;
    if (!p) return;
    $("sub").innerHTML =
      `<span class="chip">${p.level_label}</span>目标 ${p.target_words[0]}-${p.target_words[1]} 词` +
      ` · 每 ${p.interval_minutes} 分钟一句` + (state.note ? ` · ${state.note}` : "");
  }

  function renderNext() {
    const list = $("next");
    const upcoming = state.items
      .filter((i) => !i.done && (!state.activeItem || i.seq > state.activeItem.seq))
      .slice(0, 4);
    $("nextCount").textContent = upcoming.length ? `接下来 ${upcoming.length} 句` : "";
    if (!upcoming.length) {
      list.innerHTML = `<li class="empty">学完啦，换部片或复习错题</li>`;
      return;
    }
    list.innerHTML = upcoming
      .map((i) => `<li><span class="t">${fmt(i.start_ms)}</span>
        <span class="txt">${escapeHtml(i.english)}</span></li>`)
      .join("");
  }

  function renderHistory() {
    const list = $("history");
    if (!state.history.length) {
      list.innerHTML = `<li class="empty">还没有跟读记录</li>`;
      return;
    }
    list.innerHTML = state.history
      .slice(0, 6)
      .map((h) => `<li><span class="t">${h.at}</span>
        <span class="txt">${escapeHtml(h.english || "")}</span>
        <span class="sc ${h.passed ? "pass" : "fail"}">${h.score}</span></li>`)
      .join("");
  }

  function escapeHtml(s) {
    return String(s || "").replace(/[&<>"']/g, (c) => (
      { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]
    ));
  }

  function showCard(item) {
    $("progress").textContent = `第 ${item.seq} / ${state.items.length} 句 · ${fmt(item.start_ms)}`;
    $("en").innerHTML = highlight(item.english, item.focus_words);
    $("zh").textContent = item.chinese || "";
    const words = item.focus_words || [];
    $("words").innerHTML = words
      .map((w) => `<span>${escapeHtml(w.word)} ${escapeHtml(w.meaning || "")}</span>`).join("");
    $("words").style.display = words.length ? "flex" : "none";
    $("result").textContent = "";
    $("result").className = "result";
    $("record").textContent = "开始跟读";
    $("record").disabled = false;
    $("card").classList.remove("hidden");
    $("idle").classList.add("hidden");
    renderNext();
  }

  function hideCard() {
    state.activeItem = null;
    $("card").classList.add("hidden");
    $("idle").classList.remove("hidden");
    renderNext();
  }

  function highlight(text, words) {
    if (!words || !words.length) return escapeHtml(text);
    let out = escapeHtml(text);
    words.forEach((w) => {
      const word = (w.word || "").trim();
      if (!word) return;
      const re = new RegExp(`\\b(${word.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")})\\b`, "ig");
      out = out.replace(re, "<mark>$1</mark>");
    });
    return out;
  }

  // ---------- 录音（PCM -> WAV） ----------
  let recorder = null;

  async function startRecording() {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    const ctx = new AudioContext();
    if (ctx.state === "suspended") await ctx.resume();
    const source = ctx.createMediaStreamSource(stream);
    const proc = ctx.createScriptProcessor(4096, 1, 1);
    const chunks = [];
    proc.onaudioprocess = (e) => chunks.push(new Float32Array(e.inputBuffer.getChannelData(0)));
    source.connect(proc);
    proc.connect(ctx.destination);
    recorder = { stream, ctx, source, proc, chunks, sampleRate: ctx.sampleRate, startedAt: performance.now() };
  }

  async function stopRecording() {
    const r = recorder;
    recorder = null;
    if (!r) return null;
    r.proc.disconnect();
    r.source.disconnect();
    r.stream.getTracks().forEach((t) => t.stop());
    await r.ctx.close();
    const length = r.chunks.reduce((n, c) => n + c.length, 0);
    const merged = new Float32Array(length);
    let offset = 0;
    r.chunks.forEach((c) => { merged.set(c, offset); offset += c.length; });
    return new Blob([encodeWAV(merged, r.sampleRate)], { type: "audio/wav" });
  }

  function encodeWAV(samples, sampleRate) {
    const buffer = new ArrayBuffer(44 + samples.length * 2);
    const view = new DataView(buffer);
    const writeStr = (o, s) => { for (let i = 0; i < s.length; i++) view.setUint8(o + i, s.charCodeAt(i)); };
    writeStr(0, "RIFF");
    view.setUint32(4, 36 + samples.length * 2, true);
    writeStr(8, "WAVE");
    writeStr(12, "fmt ");
    view.setUint32(16, 16, true);
    view.setUint16(20, 1, true);
    view.setUint16(22, 1, true);
    view.setUint32(24, sampleRate, true);
    view.setUint32(28, sampleRate * 2, true);
    view.setUint16(32, 2, true);
    view.setUint16(34, 16, true);
    writeStr(36, "data");
    view.setUint32(40, samples.length * 2, true);
    let idx = 44;
    for (let i = 0; i < samples.length; i++, idx += 2) {
      const s = Math.max(-1, Math.min(1, samples[i]));
      view.setInt16(idx, s < 0 ? s * 0x8000 : s * 0x7fff, true);
    }
    return buffer;
  }

  function toBase64(bytes) {
    let bin = "";
    const chunk = 0x8000;
    for (let i = 0; i < bytes.length; i += chunk) {
      bin += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
    }
    return btoa(bin);
  }

  $("record").addEventListener("click", async () => {
    try {
      await handleRecordClick();
    } catch (err) {
      state.recording = false;
      recorder = null;
      $("record").disabled = false;
      $("record").textContent = "重新跟读";
      $("result").className = "result fail";
      $("result").textContent = "出错：" + (err?.message || err);
    }
  });

  async function handleRecordClick() {
    if (!state.recording) {
      await startRecording();
      state.recording = true;
      $("record").textContent = "停止并提交";
      $("result").className = "result recording";
      $("result").textContent = "正在录音… 先读英文，再说出中文意思。";
      return;
    }

    state.recording = false;
    $("record").disabled = true;
    $("record").textContent = "评分中…";
    const startedAt = recorder?.startedAt || performance.now();
    const blob = await stopRecording();
    if (!blob) return;
    const item = state.activeItem;
    if (!item) throw new Error("没有待评分的句子");
    const studyMs = Math.round(performance.now() - startedAt);

    const resp = await send({
      type: "SUBMIT_ATTEMPT",
      sessionId: state.sessionId,
      planItemId: item.id,
      studyMs,
      audioBase64: toBase64(new Uint8Array(await blob.arrayBuffer())),
    });

    $("record").disabled = false;
    $("record").textContent = "重新跟读";
    if (!resp || !resp.ok) {
      $("result").className = "result fail";
      $("result").textContent = "评分失败：" + (resp?.error || "未知错误");
      return;
    }
    const d = resp.data;
    $("result").className = "result " + (d.passed ? "pass" : "fail");
    $("result").textContent =
      `${d.passed ? "✅ 通过" : "再练一次"}  分数 ${d.score}\n` +
      `发音：${d.pronunciation_feedback}\n含义：${d.meaning_feedback}`;

    const now = new Date();
    state.history.unshift({
      at: `${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")} ` +
          now.toTimeString().slice(0, 5),
      english: item.english,
      score: d.score,
      passed: d.passed,
    });
    renderHistory();

    if (d.passed) {
      item.done = true;
      renderHeader();
      setTimeout(() => { hideCard(); resumeVideo(); }, 1600);
    }
  }

  $("replay").addEventListener("click", () => {
    const v = findVideo();
    if (!v || !state.activeItem) return;
    v.currentTime = state.activeItem.start_ms / 1000;
    v.play();
  });

  $("skip").addEventListener("click", () => {
    hideCard();
    resumeVideo();
  });

  function resumeVideo() {
    const v = findVideo();
    if (v) v.play().catch(() => {});
  }

  // ---------- 时间轴触发 ----------
  function tick() {
    const v = findVideo();
    if (!v || !state.enabled || !state.items.length || state.activeItem) return;
    const t = v.currentTime * 1000;
    for (const item of state.items) {
      if (item.done || state.triggered.has(item.id)) continue;
      if (t >= item.start_ms - 250 && t <= item.end_ms) {
        state.triggered.add(item.id);
        state.activeItem = item;
        v.pause();
        showCard(item);
        return;
      }
    }
  }

  setInterval(tick, 250);

  // ---------- 初始化：读画像 -> 计划 -> 会话 ----------
  async function init() {
    layout();
    const title = guessTitle();
    $("sub").textContent = "正在读取你的学习记录…";

    let planId = null;
    const next = await send({ type: "NEXT_PLAN", title });
    if (next && next.ok && next.data && next.data.plan_id) {
      planId = next.data.plan_id;
      state.plan = { title: next.data.title };
      state.profile = next.data.profile;
      state.note = next.data.note || "";
      $("sub").innerHTML =
        `<span class="chip">${state.profile.level_label}</span>` +
        `目标 ${state.profile.target_words[0]}-${state.profile.target_words[1]} 词 · ` +
        `均分 ${state.profile.avg_score}`;
    } else {
      const m = await send({ type: "MATCH_PLAN", title });
      if (!m || !m.ok || !m.data.matched) {
        $("title").textContent = title || "跟读教练";
        $("sub").textContent = m?.ok ? "这部片还没有学习计划" : "连不上本地服务，检查后端是否在跑";
        $("idle").textContent = "先在本地生成这部片的学习计划，再回来播放";
        return;
      }
      planId = m.data.plan_id;
      state.plan = { title: m.data.title };
    }

    const s = await send({ type: "START_SESSION", planId });
    if (!s || !s.ok) {
      $("sub").textContent = "会话创建失败：" + (s?.error || "");
      return;
    }
    state.sessionId = s.data.session_id;
    state.items = s.data.items;
    if (!state.plan) state.plan = { title: s.data.title };
    renderHeader();
    renderNext();

    const h = await send({ type: "HISTORY", limit: 20 });
    if (h && h.ok) state.history = h.data || [];
    renderHistory();

    const t = await send({ type: "TODAY" });
    if (t && t.ok && t.data) {
      $("todayStat").textContent = `今日 ${t.data.count} 句 · 均分 ${t.data.avg_score}`;
    }
  }

  const waitVideo = setInterval(() => {
    if (findVideo()) {
      clearInterval(waitVideo);
      init();
    }
  }, 1000);
  setTimeout(() => clearInterval(waitVideo), 60000);
})();
