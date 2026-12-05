// 爱奇艺页面注入：匹配影片计划 -> 到时暂停 -> 显示表达 -> 录音跟读 -> 评分
(() => {
  const HOST = location.host;
  if (!HOST.includes("iqiyi.com")) return;
  if (window.__aiEnglishCoachLoaded) return;
  window.__aiEnglishCoachLoaded = true;

  const state = {
    enabled: true,
    plan: null,
    sessionId: null,
    items: [],
    cursor: 0,
    activeItem: null,
    triggered: new Set(),
    video: null,
    recording: false,
    startedAt: 0,
  };

  // ---------- 工具 ----------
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

  // ---------- UI ----------
  const host = document.createElement("div");
  host.id = "ai-english-coach-root";
  const shadow = host.attachShadow({ mode: "open" });
  shadow.innerHTML = `
    <style>
      :host { all: initial; }
      .bar { position: fixed; right: 16px; bottom: 90px; z-index: 2147483600;
        background: #111a2e; color: #fff; border-radius: 999px; padding: 8px 14px;
        font: 13px/1.5 -apple-system, "PingFang SC", sans-serif; display: flex; gap: 10px;
        align-items: center; box-shadow: 0 6px 24px rgba(0,0,0,.35); }
      .bar button { all: unset; cursor: pointer; color: #9ecbff; font-size: 13px; }
      .card { position: fixed; left: 50%; bottom: 96px; transform: translateX(-50%);
        width: min(720px, 92vw); z-index: 2147483601;
        background: rgba(12,18,32,.97); color: #fff; border-radius: 18px;
        padding: 20px 22px; font: 15px/1.6 -apple-system, "PingFang SC", sans-serif;
        box-shadow: 0 12px 40px rgba(0,0,0,.5); display: none; }
      .card.show { display: block; }
      .tag { font-size: 12px; color: #8ab4f8; letter-spacing: .08em; text-transform: uppercase; }
      .en { font-size: 24px; font-weight: 600; margin: 8px 0 6px; line-height: 1.4; }
      .en mark { background: #ffd666; color: #1a1a1a; border-radius: 4px; padding: 0 3px; }
      .zh { color: #b8c4d9; font-size: 14px; }
      .words { margin-top: 10px; display: flex; flex-wrap: wrap; gap: 8px; }
      .words span { background: #1e2a44; border-radius: 999px; padding: 3px 10px; font-size: 12px; color: #cfe0ff; }
      .actions { margin-top: 16px; display: flex; gap: 10px; align-items: center; }
      .actions button { border: none; border-radius: 10px; padding: 10px 18px; font-size: 14px;
        cursor: pointer; font-family: inherit; }
      .primary { background: #3b82f6; color: #fff; }
      .primary:disabled { background: #33456b; cursor: default; }
      .ghost { background: #1e2a44; color: #cfe0ff; }
      .result { margin-top: 12px; font-size: 13px; color: #cfe0ff; white-space: pre-wrap; }
      .result.pass { color: #7ee2a8; }
      .result.fail { color: #ffb3b3; }
      .hint { font-size: 12px; color: #8899b3; margin-top: 8px; }
      .recording { color: #ff8a8a; }
    </style>
    <div class="bar">
      <span id="status">跟读教练</span>
      <button id="toggle">关闭</button>
    </div>
    <div class="card" id="card">
      <div class="tag" id="progress"></div>
      <div class="en" id="en"></div>
      <div class="zh" id="zh"></div>
      <div class="words" id="words"></div>
      <div class="actions">
        <button class="primary" id="record">开始跟读</button>
        <button class="ghost" id="replay">重听原句</button>
        <button class="ghost" id="skip">跳过</button>
      </div>
      <div class="result" id="result"></div>
      <div class="hint">先朗读英文，再说出中文意思；说完点“停止并提交”。</div>
    </div>
  `;
  document.documentElement.appendChild(host);

  const $ = (id) => shadow.getElementById(id);
  $("toggle").addEventListener("click", () => {
    state.enabled = !state.enabled;
    $("toggle").textContent = state.enabled ? "关闭" : "开启";
    $("status").textContent = state.enabled ? "跟读教练" : "已关闭";
    if (!state.enabled) hideCard();
  });

  function showCard(item) {
    $("progress").textContent = `第 ${item.seq} / ${state.items.length} 句`;
    $("en").innerHTML = highlight(item.english, item.focus_words);
    $("zh").textContent = item.chinese || "";
    $("words").innerHTML = (item.focus_words || [])
      .map((w) => `<span>${w.word || ""} ${w.meaning || ""}</span>`).join("");
    $("result").textContent = "";
    $("result").className = "result";
    $("record").textContent = "开始跟读";
    $("record").disabled = false;
    $("card").classList.add("show");
  }

  function hideCard() {
    $("card").classList.remove("show");
    state.activeItem = null;
  }

  function highlight(text, words) {
    if (!words || !words.length) return text;
    let out = text;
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
      $("result").textContent = "正在录音… 先读英文，再说中文意思。";
      $("result").className = "result recording";
      return;
    }

    state.recording = false;
    $("record").disabled = true;
    $("record").textContent = "评分中…";
    const startedAt = recorder?.startedAt || performance.now();
    const blob = await stopRecording();
    if (!blob) return;
    const item = state.activeItem;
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
      $("result").textContent = "评分失败：" + (resp?.error || "未知错误");
      $("result").className = "result fail";
      return;
    }
    const d = resp.data;
    $("result").className = "result " + (d.passed ? "pass" : "fail");
    $("result").textContent =
      `${d.passed ? "✅ 通过" : "再练一次"}  分数 ${d.score}\n` +
      `发音：${d.pronunciation_feedback}\n含义：${d.meaning_feedback}`;
    if (d.passed) {
      item.done = true;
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

  // ---------- 初始化匹配 ----------
  async function init() {
    const title = guessTitle();
    $("status").textContent = "匹配中…";
    const m = await send({ type: "MATCH_PLAN", title });
    if (!m || !m.ok || !m.data.matched) {
      $("status").textContent = "无匹配计划";
      $("toggle").style.display = "none";
      return;
    }
    const s = await send({ type: "START_SESSION", planId: m.data.plan_id });
    if (!s || !s.ok) {
      $("status").textContent = "会话创建失败";
      return;
    }
    state.sessionId = s.data.session_id;
    state.items = s.data.items;
    state.plan = m.data;
    $("status").textContent = `${m.data.title} · ${state.items.length} 句`;
  }

  const waitVideo = setInterval(() => {
    if (findVideo()) {
      clearInterval(waitVideo);
      init();
    }
  }, 1000);
  setTimeout(() => clearInterval(waitVideo), 60000);
})();
