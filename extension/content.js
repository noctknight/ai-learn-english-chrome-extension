// 爱奇艺页面注入：读画像 -> 计划 -> 到时暂停 -> 语音播报示范 -> 自动录音 -> 完整性判断/校准打分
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
    planId: null,
    recording: false,
    offsetMs: 0,
    offsetManual: false,
    items: [],
    activeItem: null,
    triggered: new Set(),
    video: null,
    history: [],
    note: "",
    cycleToken: 0,
    running: false,
    briefs: {},
    lastT: null,
    activeProfile: null,     // {id, name, level_label}
    resumeMs: null,          // 上次学到哪（/plans/next 返回）
    resumePending: 0,
    dueReview: 0,            // 本片到期待复习的句数（/plans/next 返回）
    window: null,            // {start, end} 今天这一段的时间窗（影片毫秒）
    windowMinutes: 0,
    windowDone: false,
    gateCanceled: false,     // 用户在选人卡片上点了「先不选 / 今天先不学」
    generating: false,       // 正在生成学习计划（第一次进新片）
    version: null,           // {mine, min, rec, server, blocked, outdated, behindServer}
  };

  const send = (msg) => new Promise((resolve) => chrome.runtime.sendMessage(msg, resolve));
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  const SITE_ONLY = /^(爱奇艺|iQIYI|奇艺|腾讯视频|优酷|芒果TV|首页|搜索|搜索结果|电视剧|电影|综艺|动漫|少儿|会员|登录|注册|播放|全屏|正版视频|正版高清|高清正版|立即播放|免费观看|在线播放)$/i;

  // 片名清洗：去书名号、去站点后缀、去营销词，但别把 "Spider-Man" 这种连字符切断
  function titleCase(raw) {
    let t = String(raw || "").replace(/[\u200b\u00a0]/g, " ").trim();
    t = t.replace(/\s*[-–—|｜]\s*(爱奇艺|iQIYI|奇艺|腾讯视频|优酷|芒果TV).*$/gi, "");
    t = t.replace(/\s+[-–—|｜]\s+.*$/, "");
    t = t.replace(/[（(](电影|电视剧|综艺|动漫|少儿|纪录)[)）]/g, "");
    t = t.replace(/《|》|「|」|【|】|“|”|"/g, "");
    t = t.replace(/在线观看|海量|正版视频|正版|视频|影视|高清|超清|完整版|免费观看|免费|正片|国语版|中文版|全集|片花|预告|抢先版|蓝光|1080P|4K|VIP/gi, "");
    t = t.replace(/第\s*\d+\s*[集期]/g, "");
    t = t.replace(/^[\s:：·\-–—|]+|[\s:：·\-–—|]+$/g, "");
    return t.trim();
  }

  // 平台页面的 og:title / h1 常常把「片名 + 类型 + 年份 + 评分 + 导航」拼成一坨，
  // 直接当片名去搜一定是 0 结果，先把噪声行剥掉再交给后端。
  const NOISE_LINE = /^(电视剧|电视连续剧|连续剧|剧集|电影|综艺|动漫|动画|纪录片|预告|花絮|正片|详情|速看|简介|评论|选集|相关推荐|搜索历史|热搜|登录|开通会员|VIP|高清|超清|蓝光|\d+(\.\d+)?\s*分?|\d{4}年?|\d{4}\/.*)$/;

  function cleanCandidate(raw) {
    let t = String(raw || "");
    const lines = t.split(/[\r\n]+/).map((x) => x.trim()).filter(Boolean);
    if (lines.length > 1) {
      const kept = lines.filter((x) => !NOISE_LINE.test(x) && !/^\d+(\.\d+)?\s*分?$/.test(x));
      t = kept[0] || lines[0];
    }
    t = titleCase(t);
    if (!t) return "";
    t = t.replace(/爱奇艺|iQIYI|腾讯视频|优酷|芒果TV/gi, "");
    t = t.replace(/^[\s:：·\-–—|]+|[\s:：·\-–—|]+$/g, "").trim();
    if (!t || SITE_ONLY.test(t)) return "";
    if (t.length < 2 || t.length > 40) return "";
    if (/^\d+$/.test(t)) return "";
    if (!/[\u4e00-\u9fa5A-Za-z]/.test(t)) return "";
    return t;
  }

  // 多来源候选：结构化数据 > og > 标题 > 页面标题栏。
  // 爱奇艺这类页面 og:title / title / h1 经常就是站点名，所以候选要清洗后再逐个试。
  function titleCandidates() {
    const out = [];
    const push = (v) => {
      const c = cleanCandidate(v);
      if (c && !out.includes(c)) out.push(c);
    };

    document.querySelectorAll('script[type="application/ld+json"]').forEach((el) => {
      try {
        const data = JSON.parse(el.textContent || "{}");
        (Array.isArray(data) ? data : [data]).forEach((o) => {
          if (!o || typeof o !== "object") return;
          push(o.name || o.title || (o.itemOffered && o.itemOffered.name) || "");
        });
      } catch (e) { /* ignore */ }
    });

    ["og:title", "twitter:title"].forEach((prop) => {
      const m = document.querySelector(`meta[property="${prop}"],meta[name="${prop}"]`);
      if (m && m.content) push(m.content);
    });

    push(document.title);
    document.querySelectorAll("h1,h2").forEach((h) => push(h.innerText));

    // 播放器标题栏：类名里带 title 且文字短、子节点少
    document.querySelectorAll('[class*="title"],[class*="Title"],[class*="name"]').forEach((el) => {
      if (el.children.length > 2) return;
      const t = (el.innerText || "").trim();
      if (t && t.length <= 40) push(t);
    });

    return out.slice(0, 6);
  }

  function guessTitle() {
    return titleCandidates()[0] || "";
  }

  // 页面上可能同时存在多个 video（广告层、预加载层），选真正在放的那个
  function findVideo() {
    const list = Array.from(document.querySelectorAll("video"));
    if (!list.length) {
      state.video = null;
      return null;
    }
    const visible = (v) => {
      const r = v.getBoundingClientRect();
      return r.width > 100 && r.height > 60;
    };
    if (state.video && list.includes(state.video) && visible(state.video)) return state.video;
    const pick =
      list.find((v) => !v.paused && v.readyState >= 2 && visible(v)) ||
      list.find((v) => visible(v) && v.currentTime > 0) ||
      list.find(visible) ||
      list[0];
    state.video = pick;
    return pick;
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
        position: fixed; top: 12px; bottom: 76px; z-index: 2147483600;
        visibility: hidden;
        box-sizing: border-box; left: auto; right: 12px;
        width: min(608px, calc(100vw - 24px));
        display: flex; flex-direction: column; gap: 12px; padding: 18px 18px 14px;
        background: linear-gradient(165deg, rgba(16,24,42,.97), rgba(8,12,22,.97)); color: #fff; border-radius: 18px;
        font: 14px/1.6 -apple-system, "PingFang SC", sans-serif;
        box-shadow: 0 18px 52px rgba(0,0,0,.55), inset 0 1px 0 rgba(140,190,255,.18);
        border: 1px solid rgba(120,170,255,.16);
        backdrop-filter: blur(12px); overflow: hidden;
      }
      .shell.armed { visibility: visible; }
      .shell::before { content: ""; position: absolute; inset: 0 0 auto; height: 160px; pointer-events: none;
        background: radial-gradient(120% 100% at 18% 0%, rgba(78,150,255,.20), rgba(10,18,34,0) 70%); }
      .orbRow { display: flex; flex-direction: column; align-items: center; gap: 2px;
        margin: -2px 0 4px; pointer-events: none; }
      .orb { width: 52%; aspect-ratio: 1 / 1; height: auto; display: block; }
      /* 学习卡片展开时把光球收一档，别把句子和按钮挤出面板 */
      .shell.busy .orb { width: 30%; }
      .orbText { font-size: 10px; letter-spacing: .18em; color: #6d86ab; white-space: nowrap; }
      .shell.compact .orb { width: 40%; }
      .shell.compact .orbText { display: none; }
      .shell.compact { padding: 12px 14px 10px; gap: 8px; border-radius: 14px; }
      .shell.compact .en { font-size: 21px; margin: 6px 0; }
      .shell.compact .card { padding: 12px 12px 10px; }
      .shell.compact .body { gap: 10px; }
      .shell.compact .list li { padding: 6px 8px; }
      .shell.closed { display: none; }
      .bubble { all: unset; position: fixed; right: 18px; top: 50%; transform: translateY(-50%);
        z-index: 2147483601;
        box-sizing: border-box; width: 46px; height: 46px; border-radius: 50%;
        display: none; place-items: center; cursor: pointer;
        color: #cfe0ff; font: 700 15px/1 -apple-system, "PingFang SC", sans-serif;
        background: linear-gradient(180deg, rgba(32,46,74,.98), rgba(18,26,42,.98));
        border: 1px solid rgba(120,170,255,.45); box-shadow: 0 10px 28px rgba(0,0,0,.45); }
      .bubble.show { display: grid; }
      .bubble.alert { border-color: #ffd166;
        box-shadow: 0 0 0 2px rgba(255,209,102,.35), 0 10px 28px rgba(0,0,0,.45); }
      .bubble:hover { border-color: #9ecbff; color: #fff; }
      .head { display: flex; align-items: flex-start; gap: 10px; }
      .head .meta { flex: 1; min-width: 0; }
      .title { font-size: 15px; font-weight: 700;
        white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
      .sub { font-size: 12px; color: #8fa4c4; margin-top: 3px; line-height: 1.5; }
      .chip { font-size: 11px; padding: 2px 8px; border-radius: 999px;
        background: #1b2740; color: #9ecbff; margin-right: 6px; }
      .head button { all: unset; cursor: pointer; color: #8fa4c4; font-size: 12px; padding: 2px 4px; }
      .body { flex: 1; overflow-y: auto; display: flex; flex-direction: column; gap: 16px; padding-right: 4px; }
      .card { background: linear-gradient(180deg, rgba(28,40,66,.9), rgba(16,23,39,.9));
        border: 1px solid rgba(120,170,255,.14); border-radius: 14px; padding: 18px 18px 14px;
        box-shadow: inset 0 1px 0 rgba(150,200,255,.10); }
      .card.hidden { display: none; }
      .tag { font-size: 11px; color: #8ab4f8; letter-spacing: .1em; text-transform: uppercase; }
      .en { font-size: 27px; font-weight: 650; margin: 10px 0; line-height: 1.38; }
      .en mark { background: #ffd666; color: #14181f; border-radius: 5px; padding: 0 4px; }
      .zh { color: #b8c4d9; font-size: 15px; }
      .badges { margin-top: 12px; display: flex; flex-wrap: wrap; gap: 6px; }
      .badges span { font-size: 11px; padding: 2px 9px; border-radius: 999px;
        background: #1b2740; color: #9ecbff; border: 1px solid rgba(120,170,255,.18); }
      .badges span.gre { background: #3a2230; color: #ffa8c6; border-color: rgba(255,120,160,.25); }
      .grammar { margin-top: 10px; font-size: 12.5px; color: #a8bad4; line-height: 1.7; }
      .grammar b { color: #d7e6ff; font-weight: 600; }
      .status { margin-top: 14px; font-size: 13.5px; color: #ffd666; min-height: 20px; display: flex; align-items: center; gap: 8px; }
      .status::before { content: ""; width: 7px; height: 7px; border-radius: 50%; background: currentColor;
        animation: pulse 1.1s infinite ease-in-out; }
      @keyframes pulse { 0%,100% { opacity: .35; transform: scale(.8); } 50% { opacity: 1; transform: scale(1); } }
      .status.idle { color: #7f93b3; }
      .status.idle::before { display: none; }
      .calib { margin-top: 10px; display: flex; align-items: center; gap: 8px; font-size: 12px; color: #8fa4c4; }
      .calib button { all: unset; cursor: pointer; padding: 4px 9px; border-radius: 7px;
        background: #1b2740; color: #9ecbff; font-size: 11.5px; }
      .calib button:hover { background: #24324f; }
      .calib b { font-variant-numeric: tabular-nums; color: #ffd666; min-width: 42px; text-align: center; }
      .actions { margin-top: 12px; display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
      .actions button { border: none; border-radius: 11px; padding: 11px 18px; font-size: 14px;
        cursor: pointer; font-family: inherit; font-weight: 600; }
      .primary { background: #3b82f6; color: #fff; }
      .primary:hover { background: #2f74e8; }
      .primary:disabled { background: #33456b; cursor: default; }
      .ghost { background: #1e2a44; color: #cfe0ff; }
      .result { margin-top: 12px; display: none; }
      .result.show { display: block; }
      .scoreRow { display: flex; align-items: baseline; gap: 10px; }
      .scoreNum { font-size: 34px; font-weight: 700; font-variant-numeric: tabular-nums; }
      .scoreNum.pass { color: #7ee2a8; }
      .scoreNum.fail { color: #ffb3b3; }
      .scoreTag { font-size: 12px; color: #9fb0c9; }
      .dims { display: flex; gap: 14px; margin-top: 8px; font-size: 11.5px; color: #8fa4c4; flex-wrap: wrap; }
      .corrections { margin-top: 10px; display: flex; flex-direction: column; gap: 6px; }
      .corrections div { font-size: 12.5px; color: #ffc9c9; background: rgba(255,120,120,.08);
        border-radius: 8px; padding: 7px 10px; line-height: 1.6; }
      .corrections div b { color: #ffd9d9; }
      .feedback { margin-top: 10px; font-size: 12.5px; color: #c6d3e6; line-height: 1.65; }
      .idle { color: #8fa4c4; font-size: 13px; text-align: center; padding: 22px 8px;
        border: 1px dashed rgba(255,255,255,.14); border-radius: 12px; }
      .idle.hidden { display: none; }
      .block h4 { margin: 0 0 8px; font-size: 12px; color: #7d90ad; font-weight: 600;
        letter-spacing: .08em; display: flex; justify-content: space-between; }
      .block h4 em { font-style: normal; color: #5f7393; letter-spacing: 0; }
      .fixRow { display: flex; gap: 8px; margin-top: 10px; }
      .fixRow input { flex: 1; min-width: 0; box-sizing: border-box; padding: 8px 10px;
        border-radius: 9px; border: 1px solid rgba(255,255,255,.16);
        background: rgba(255,255,255,.06); color: #eaf1ff; font-size: 13px; }
      .list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 7px; }
      .list li { background: rgba(255,255,255,.035); border-radius: 9px; padding: 8px 10px;
        font-size: 12.5px; color: #c6d3e6; display: flex; gap: 8px; align-items: baseline; }
      .list li .t { color: #7f93b3; font-variant-numeric: tabular-nums; flex: none; min-width: 40px; }
      .list li .txt { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
      .list li .sc { flex: none; font-variant-numeric: tabular-nums; font-weight: 700; }
      .list li .sc.pass { color: #7ee2a8; }
      .list li .sc.fail { color: #ffb3b3; }
      .list .empty { color: #5f7393; font-size: 12px; background: none; padding: 2px; }
      /* 首次使用 / 切换学习者：盖住整页的设置卡片 */
      .gate { position: fixed; inset: 0; z-index: 2147483602; display: grid; place-items: center;
        background: rgba(4,8,16,.72); backdrop-filter: blur(6px);
        font: 14px/1.65 -apple-system, "PingFang SC", sans-serif; }
      .gate.hidden { display: none; }
      .gateCard { width: min(420px, calc(100vw - 40px)); max-height: calc(100vh - 80px); overflow-y: auto;
        box-sizing: border-box; padding: 22px 22px 18px; border-radius: 18px; color: #e8f0ff;
        background: linear-gradient(165deg, rgba(18,27,46,.99), rgba(9,14,25,.99));
        border: 1px solid rgba(120,170,255,.22); box-shadow: 0 24px 64px rgba(0,0,0,.6); }
      .gateCard h3 { margin: 0; font-size: 17px; }
      .gateCard p { margin: 6px 0 0; font-size: 12.5px; color: #8fa4c4; }
      .gateCard label { display: block; margin: 14px 0 0; font-size: 12.5px; color: #a8bad4; }
      .gateCard input { width: 100%; box-sizing: border-box; margin-top: 6px; padding: 9px 11px;
        border-radius: 10px; border: 1px solid rgba(255,255,255,.16);
        background: rgba(255,255,255,.06); color: #eaf1ff; font-size: 14px; font-family: inherit; }
      .gateCard input:focus { outline: none; border-color: #3b82f6; }
      .gateLevels { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; margin-top: 8px; }
      .gateLevels button { all: unset; cursor: pointer; padding: 9px 10px; border-radius: 10px;
        background: #141f33; border: 1px solid rgba(120,170,255,.18); color: #c6d3e6; font-size: 12.5px; line-height: 1.5; }
      .gateLevels button b { display: block; font-size: 13px; color: #e8f0ff; }
      .gateLevels button.on { border-color: #3b82f6; background: rgba(59,130,246,.16); }
      .gateList { display: flex; flex-direction: column; gap: 8px; margin-top: 14px; }
      .gateList button { all: unset; cursor: pointer; padding: 11px 12px; border-radius: 11px;
        background: #141f33; border: 1px solid rgba(120,170,255,.18); color: #dbe7ff; font-size: 13.5px;
        display: flex; justify-content: space-between; gap: 10px; }
      .gateList button em { font-style: normal; color: #7f93b3; font-size: 12px; }
      .gateList button:hover { border-color: #9ecbff; }
      .gateSubmit { width: 100%; margin-top: 16px; padding: 11px 0; border: none; border-radius: 11px;
        background: #3b82f6; color: #fff; font-size: 14.5px; font-weight: 700; cursor: pointer; font-family: inherit; }
      .gateSubmit:disabled { background: #33456b; cursor: default; }
      .gateErr { margin-top: 10px; font-size: 12.5px; color: #ffb3b3; min-height: 18px; }
      .gateFoot { margin-top: 10px; display: flex; justify-content: space-between; }
      .gateFoot button { all: unset; cursor: pointer; font-size: 12px; color: #7f93b3; }
      .gateFoot button:hover { color: #9ecbff; }
      /* 每进一部片先问「今天看多久」 */
      .durGrid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; margin-top: 10px; }
      .durGrid button { all: unset; cursor: pointer; text-align: center; padding: 10px 4px;
        border-radius: 10px; border: 1px solid rgba(120,170,255,.22); background: #121a2c;
        color: #dbe6f7; font-size: 13px; }
      .durGrid button.on { border-color: #3b82f6; background: rgba(59,130,246,.18); color: #fff; }
      .startLine { margin-top: 12px; font-size: 12.5px; color: #9ecbff; }
      .startLine b { color: #fff; font-weight: 700; }
      .sumList { margin-top: 12px; max-height: 210px; overflow-y: auto;
        border-top: 1px solid rgba(255,255,255,.08); }
      .sumRow { display: flex; gap: 8px; align-items: baseline; padding: 7px 2px; cursor: pointer;
        border-bottom: 1px solid rgba(255,255,255,.05); font-size: 12.5px; color: #cfe0f5; }
      .sumRow:hover { color: #fff; background: rgba(90,150,255,.08); }
      .sumRow .txt { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
      .sumRow .sc { flex: none; font-variant-numeric: tabular-nums; font-weight: 700; }
      .sumRow .sc.pass { color: #7ee2a8; }
      .sumRow .sc.fail { color: #ffb3b3; }
      .sumMeta { margin-top: 10px; font-size: 12px; color: #8fa4c4; }
      .badges span.rev { background: #2a2340; color: #c9b6ff; border-color: rgba(160,130,255,.35); }
      .startHint { margin-top: 6px; font-size: 12px; color: #7f93b3; line-height: 1.5; }
      .who { font-size: 11.5px; padding: 2px 8px; border-radius: 999px; cursor: pointer;
        background: #1b2740; color: #9ecbff; border: 1px solid rgba(120,170,255,.18); }
      .toast { position: absolute; left: 50%; bottom: 12px; transform: translateX(-50%);
        max-width: 92%; font-size: 12px; padding: 7px 12px; border-radius: 999px;
        background: rgba(20,32,55,.95); color: #cfe0f5; border: 1px solid rgba(120,170,255,.25);
        box-shadow: 0 6px 24px rgba(0,0,0,.35); z-index: 9; transition: opacity .4s; }
      .toast.hidden { display: none; }
      .toast.ok { color: #9fe8bb; border-color: rgba(110,220,160,.35); }
      .toast.bad { color: #ffc4c4; border-color: rgba(255,140,140,.35); }
    </style>
    <div class="shell" id="shell">
      <div class="orbRow">
        <canvas class="orb" id="orb"></canvas>
        <div class="orbText" id="orbText">等待</div>
      </div>
      <div class="head">
        <div class="meta">
          <div class="title" id="title">跟读教练</div>
          <div class="sub" id="sub">正在读取你的学习记录…</div>
        </div>
        <button class="who" id="who" title="切换学习者">设置</button>
        <button id="toggle">收起</button>
      </div>
      <div class="body">
        <div class="idle" id="idle">播放到学习点时会自动暂停</div>
        <div class="card hidden" id="card">
          <div class="tag" id="progress"></div>
          <div class="en" id="en"></div>
          <div class="zh" id="zh"></div>
          <div class="badges" id="badges"></div>
          <div class="grammar" id="grammar"></div>
          <div class="status idle" id="status">准备中</div>
          <div class="result" id="result">
            <div class="scoreRow">
              <span class="scoreNum" id="scoreNum">0</span>
              <span class="scoreTag" id="scoreTag"></span>
            </div>
            <div class="dims" id="dims"></div>
            <div class="corrections" id="corrections"></div>
            <div class="feedback" id="feedback"></div>
          </div>
          <div class="calib">
            <span>字幕和画面差？</span>
            <button id="offBack">提前 0.5s</button>
            <b id="offVal">0.0s</b>
            <button id="offFwd">延后 0.5s</button>
          </div>
          <div class="actions">
            <button class="primary" id="record" disabled>重读一遍</button>
            <button class="ghost" id="skip">跳过</button>
          </div>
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
      <div class="toast hidden" id="toast"></div>
    </div>
    <button class="bubble" id="bubble" title="展开跟读教练">英</button>
    <div class="gate hidden" id="gate">
      <div class="gateCard">
        <h3 id="gateTitle">先认识一下</h3>
        <p id="gateHint">一台电脑可以给多个小朋友各建一份档案，学习计划和记录互不干扰。</p>
        <div class="gateList" id="gateList"></div>
        <div id="gateForm">
          <label>昵称<input id="pName" maxlength="24" placeholder="例如 小雨" /></label>
          <label>年龄（可选）<input id="pAge" type="number" min="3" max="99" placeholder="例如 7" /></label>
          <label>英语水平（不确定选「入门」，学几句后会自动校准）</label>
          <div class="gateLevels" id="pLevels">
            <button data-level="starter"><b>入门</b>3-8 词，刚开口</button>
            <button data-level="beginner" class="on"><b>初级</b>4-9 词，能跟短句</button>
            <button data-level="elementary"><b>进阶</b>5-11 词，句子能听懂</button>
            <button data-level="intermediate"><b>熟练</b>7-14 词，挑战长句</button>
          </div>
        </div>
        <div class="gateErr" id="gateErr"></div>
        <button class="gateSubmit" id="gateSubmit">开始学习</button>
        <div class="gateFoot">
          <button id="gateManage">管理多个学习者</button>
          <button id="gateRefresh">刷新</button>
          <button id="gateClose">先不选</button>
        </div>
      </div>
    </div>
    <div class="gate hidden" id="startGate">
      <div class="gateCard">
        <h3>今天看多久？</h3>
        <p id="startWho">选一个学习者，再定今天看多少分钟。</p>
        <div class="durGrid" id="startDurs">
          <button data-min="20">20 分钟</button>
          <button data-min="30">30 分钟</button>
          <button data-min="45">45 分钟</button>
          <button data-min="60">1 小时</button>
          <button data-min="90">1.5 小时</button>
          <button data-min="120">2 小时</button>
        </div>
        <div class="startLine" id="startLine"></div>
        <div class="startHint" id="startHint">一次看太久容易走神：小学生 20–30 分钟一段，学几句就够。</div>
        <button class="gateSubmit" id="startGo">开始看电影</button>
        <div class="gateFoot">
          <button id="startSwitch">切换学习者</button>
          <button id="startSkip">今天只看电影</button>
        </div>
      </div>
    </div>
    <div class="gate hidden" id="verGate">
      <div class="gateCard">
        <h3>插件该更新了</h3>
        <p id="verWho"></p>
        <div class="startHint" id="verHow"></div>
        <div class="gateErr" id="verErr"></div>
        <button class="gateSubmit" id="verOpen">打开扩展管理页</button>
        <div class="gateFoot">
          <button id="verSkip">这次先不学</button>
        </div>
      </div>
    </div>
    <div class="gate hidden" id="endGate">
      <div class="gateCard">
        <h3 id="endTitle">今天的份额看完了</h3>
        <p id="endHint"></p>
        <div class="sumList" id="endList"></div>
        <div class="sumMeta" id="endMeta"></div>
        <button class="gateSubmit" id="endMore">再看 15 分钟</button>
        <div class="gateFoot">
          <button id="endStop">今天不看了</button>
        </div>
      </div>
    </div>
  `;
  document.documentElement.appendChild(host);

  const $ = (id) => shadow.getElementById(id);

  // ---------- 字幕音频对齐（非阻塞） ----------
  let toastTimer = null;
  function showToast(text, kind = "") {
    const box = $("toast");
    box.textContent = text;
    box.className = `toast ${kind}`.trim();
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(() => box.classList.add("hidden"), 6_000);
  }

  function makeTimeMapper(pieces) {
    return (ms) => {
      let p = pieces.find((x) => ms >= x.lo && ms <= x.hi);
      if (!p) p = ms < pieces[0].lo ? pieces[0] : pieces[pieces.length - 1];
      return Math.round(p.slope * ms + p.intercept);
    };
  }

  // 用后端返回的绝对时间覆盖本地 items：不要在前端再做一次映射，
  // 否则「本来就对齐过」的计划会被叠两遍偏移
  function applyAlignmentItems(items, pieces) {
    const byId = new Map((items || []).map((it) => [Number(it.id), it]));
    if (byId.size) {
      state.items.forEach((it) => {
        const hit = byId.get(Number(it.id));
        if (!hit) return;
        it.start_ms = Math.max(0, Number(hit.start_ms));
        it.end_ms = Math.max(it.start_ms + 100, Number(hit.end_ms));
      });
    } else if (Array.isArray(pieces) && pieces.length) {
      // 兼容旧后端：只有映射没有绝对时间
      const mapTime = makeTimeMapper(pieces);
      state.items.forEach((it) => {
        const s = Math.max(0, mapTime(it.start_ms));
        it.start_ms = s;
        it.end_ms = Math.max(s + 100, mapTime(it.end_ms));
      });
    }
    if (state.activeItem) {
      const cur = state.items.find((i) => i.id === state.activeItem.id);
      if (cur) Object.assign(state.activeItem, { start_ms: cur.start_ms, end_ms: cur.end_ms });
    }
    renderNext();
  }

  function videoUrlKey() {
    return location.href.split("#")[0];
  }

  // 后端对齐结果回来时，本地缓存的 items 按同一映射即时改写
  chrome.runtime.onMessage.addListener((msg) => {
    if (msg.type !== "ALIGN_RESULT") return;
    if (!msg.ok) {
      showToast("字幕校准没成功：" + (msg.error || ""), "bad");
      return;
    }
    const d = msg.data;
    if (!d || (!Array.isArray(d.items) && !(d.pieces || []).length)) return;
    applyAlignmentItems(d.items, d.pieces);
    // 本地再留一份：断网 / 后端换库时也能看到「这集量过」
    try {
      chrome.storage.local.set({
        [`align:${d.plan_id}`]: {
          videoUrl: videoUrlKey(),
          model: d.model || "",
          pieces: d.pieces,
          median_residual_ms: d.median_residual_ms,
          confidence: d.confidence,
          at: Date.now(),
        },
      });
    } catch (e) { /* ignore */ }
    showToast(
      `字幕已按声音校准（${d.segments} 段，残差 ${d.median_residual_ms}ms，置信度 ${Math.round(d.confidence * 100)}%）`,
      "ok"
    );
  });

  async function startTabAlignment(planId, videoUrl, force = false) {
    try {
      const r = await send({ type: "ALIGN_TAB", planId, videoUrl, force, seconds: 180 });
      if (r && !r.ok) console.warn("tab align skipped:", r.error);
    } catch (e) {
      console.warn("tab align failed:", e);
    }
  }

  // 进课程先看这一集量过没有：量过就直接套偏移，一次 ASR 都不用跑
  async function syncAlignment(planId) {
    const videoUrl = videoUrlKey();
    let rec = null;
    try {
      const r = await send({ type: "GET_ALIGNMENT", planId, videoUrl });
      if (r && r.ok && r.data && r.data.found) rec = r.data;
    } catch (e) {
      console.warn("alignment lookup failed:", e);
    }
    if (!rec) {
      await startTabAlignment(planId, videoUrl);
      return;
    }
    // 记录是「这一集 + 这个模型」的；当前计划的 items 可能还是原始时间，
    // 让后端按记录重写一遍（幂等），拿回本次真正生效的映射
    let items = null;
    let pieces = rec.pieces;
    try {
      const a = await send({ type: "APPLY_ALIGNMENT", planId, videoUrl });
      if (a && a.ok && a.data) {
        items = a.data.items || null;
        if (Array.isArray(a.data.pieces) && a.data.pieces.length) pieces = a.data.pieces;
      }
    } catch (e) {
      console.warn("apply cached alignment failed:", e);
    }
    // 后端没给绝对时间时（老版本 / 请求失败）退回按映射换算
    applyAlignmentItems(items, items ? null : pieces);
    const when = rec.updated_at ? rec.updated_at.slice(5, 16).replace("T", " ") : "";
    showToast(
      `字幕沿用 ${when} 的校准（${rec.model}，残差 ${rec.median_residual_ms}ms` +
        (rec.offset_ms == null ? "" : `，偏移 ${(rec.offset_ms / 1000).toFixed(1)}s`) + "）",
      "ok"
    );
  }

  // 想重新量一遍（换了清晰度 / 片源对不上）：控制台执行 __coachRecalibrate()
  window.__coachRecalibrate = () => {
    if (!state.planId) return "还没有进入计划";
    startTabAlignment(state.planId, videoUrlKey(), true);
    showToast("正在重新录制并校准（约 3 分钟）…");
    return "started";
  };

  // ---------- 贾维斯式光球 ----------
  // 等待（用户看视频）= 绕中心慢速自转；讲解（插件在说话）= 随音量向外律动；
  // 收听（用户在读）= 所有粒子沿 ∞ 双纽线奔跑。音量来自麦克风 RMS 或说话强度的模拟包络。
  const orb = (() => {
    const cv = $("orb");
    const g = cv.getContext("2d");
    const DPR = Math.min(2, window.devicePixelRatio || 1);
    const S = 62;                       // 绘图坐标系（所有几何都按 62 单位写）
    // 尺寸由 CSS 决定（约占面板一半宽），这里按实际像素重设分辨率，避免放大后发虚
    function fit() {
      const w = Math.max(48, Math.round(cv.clientWidth || 180));
      if (cv.width === Math.round(w * DPR)) return;
      cv.width = Math.round(w * DPR);
      cv.height = Math.round(w * DPR);
      g.setTransform((DPR * w) / S, 0, 0, (DPR * w) / S, 0, 0);
    }
    fit();
    try { new ResizeObserver(fit).observe(cv); } catch (e) { /* 老内核没有也不影响 */ }
    const C = S / 2;
    // 三层粒子：外层壳（主体）、内层薄雾（撑厚度）、少量游离亮点
    const N = 160;
    const parts = [];
    for (let i = 0; i < N; i += 1) {
      const kind = i % 10 < 3 ? "inner" : i % 17 === 0 ? "spark" : "shell";
      parts.push({
        a: (i / N) * Math.PI * 2 + Math.random() * 0.2,
        r: kind === "inner" ? 5 + Math.random() * 9 : kind === "spark" ? 22 + Math.random() * 3 : 15 + Math.random() * 5,
        w: 0.55 + Math.random() * 1.1,
        ph: Math.random() * Math.PI * 2,
        kind,
      });
    }
    const LABEL = { idle: "等待", speaking: "讲解中", listening: "在听你说", thinking: "运算中" };
    let mode = "idle";
    let level = 0;
    let smooth = 0;
    let t0 = performance.now();
    let last = t0;

    function frame(now) {
      const shell = $("shell");
      if (document.hidden || (shell && shell.classList.contains("closed"))) {
        last = now;
        requestAnimationFrame(frame);
        return;                                  // 面板收起 / 标签页在后台就别画了
      }
      const dt = Math.min(0.1, (now - last) / 1000);
      last = now;
      const t = (now - t0) / 1000;
      smooth += (level - smooth) * Math.min(1, dt * 9);
      g.clearRect(0, 0, S, S);

      const boost = (mode === "speaking" ? 0.32 : 0.18) + smooth * (mode === "speaking" ? 0.7 : 0.4);
      const halo = g.createRadialGradient(C, C, 1, C, C, C);
      halo.addColorStop(0, `rgba(130,215,255,${0.18 + boost * 0.38})`);
      halo.addColorStop(0.55, `rgba(60,140,255,${0.08 + boost * 0.16})`);
      halo.addColorStop(1, "rgba(8,16,32,0)");
      g.fillStyle = halo;
      g.beginPath();
      g.arc(C, C, C, 0, Math.PI * 2);
      g.fill();

      const listening = mode === "listening";
      const speaking = mode === "speaking";
      const thinking = mode === "thinking";
      const tint = listening ? "150,255,240" : speaking ? "160,205,255" : "110,185,255";

      if (thinking) {
        // 底圈导轨：一整圈很淡的环，让“转圈”有参照
        g.strokeStyle = "rgba(120,175,255,.22)";
        g.lineWidth = 0.9;
        g.beginPath();
        g.arc(C, C, 17, 0, Math.PI * 2);
        g.stroke();
      }

      g.globalCompositeOperation = "lighter";
      for (const p of parts) {
        let x;
        let y;
        let alpha = p.kind === "inner" ? 0.34 : 0.8;
        if (thinking) {
          // 顺时针流动的光带：粒子沿环均布，亮度按“落后光头的角度”指数衰减，像一圈在跑的进度
          const TAU = Math.PI * 2;
          const head = t * 1.7 + smooth * 0.6;              // 约 3.7 秒转一圈
          const ring = ((p.a % TAU) + TAU) % TAU;
          let d = ((head % TAU) - ring + TAU) % TAU;         // 该粒子落在光头后面多少弧度
          const trail = Math.exp(-d / 1.0);
          const rr = 16.4 + (p.kind === "inner" ? 0 : 0.9) + trail * 1.6;
          x = C + Math.cos(ring) * rr;
          y = C + Math.sin(ring) * rr;
          alpha = 0.10 + trail * 0.92;
          g.fillStyle = `rgba(${tint},${Math.max(0.08, Math.min(1, alpha))})`;
          g.beginPath();
          g.arc(x, y, 0.55 + trail * 1.35, 0, Math.PI * 2);
          g.fill();
          continue;
        }
        if (listening) {
          // 双纽线 x=cos u/(1+sin²u)，y=sin u·cos u/(1+sin²u)，跑起来就是一个横着的 8
          const u = p.a + t * (1.1 + p.w * 0.3);
          const den = 1 + Math.sin(u) * Math.sin(u);
          const A = (p.kind === "inner" ? 13 : 19) * (1 + smooth * 0.4);
          x = C + (A * Math.cos(u)) / den;
          y = C + (A * Math.sin(u) * Math.cos(u)) / den;
          alpha = 0.5 + 0.5 * Math.abs(Math.cos(u));
        } else {
          const spin = speaking ? 0.9 : 0.13;               // 等待时约 45s 转一圈
          const ang = p.a + t * spin * p.w;
          const pulse = speaking
            ? (0.5 + 0.5 * Math.sin(t * 9 + p.ph)) * (0.45 + smooth * 1.0)
            : 0.1 * Math.sin(t * 0.85 + p.ph);
          const r = p.r * (1 + pulse * 0.5) + (speaking ? smooth * 6.5 : 0);
          x = C + Math.cos(ang) * r;
          y = C + Math.sin(ang) * r;
        }
        g.fillStyle = `rgba(${tint},${Math.max(0.18, Math.min(1, alpha))})`;
        g.beginPath();
        const dot = p.kind === "inner" ? 0.7 + p.w * 0.35 : 1.0 + p.w * 0.55;
        g.arc(x, y, dot + (speaking ? smooth * 0.5 : 0), 0, Math.PI * 2);
        g.fill();
      }
      g.globalCompositeOperation = "source-over";
      if (mode === "thinking") {
        // 光头上再加一颗亮的前导点，转圈的方向一眼看出来
        const TAU = Math.PI * 2;
        const a0 = (t * 1.7 + smooth * 0.6) % TAU;
        g.fillStyle = "rgba(225,245,255,.95)";
        g.beginPath();
        g.arc(C + Math.cos(a0) * 17.4, C + Math.sin(a0) * 17.4, 1.9, 0, Math.PI * 2);
        g.fill();
      } else if (mode === "idle") {
        // 一圈慢慢扫过去的弧线：粒子是对称的，靠它才看得出“在自转”
        const ang = t * 0.5;
        g.strokeStyle = "rgba(140,210,255,.55)";
        g.lineWidth = 1.2;
        g.lineCap = "round";
        g.beginPath();
        g.arc(C, C, 24, ang, ang + Math.PI * 0.42);
        g.stroke();
        g.fillStyle = "rgba(200,240,255,.9)";
        g.beginPath();
        g.arc(C + Math.cos(ang + Math.PI * 0.42) * 24, C + Math.sin(ang + Math.PI * 0.42) * 24, 1.3, 0, Math.PI * 2);
        g.fill();
      } else if (mode === "speaking") {
        // 说话时套一圈随音量鼓胀的环
        g.strokeStyle = `rgba(150,210,255,${0.18 + smooth * 0.5})`;
        g.lineWidth = 1.6;
        g.beginPath();
        g.arc(C, C, 20 + smooth * 9, 0, Math.PI * 2);
        g.stroke();
      }
      g.fillStyle = "rgba(225,245,255,.92)";
      g.beginPath();
      g.arc(C, C, 1.5 + smooth * 2.4, 0, Math.PI * 2);
      g.fill();
      requestAnimationFrame(frame);
    }
    requestAnimationFrame(frame);

    let shown = "";
    host.dataset.orb = "idle";
    return {
      setMode(m) {
        if (!LABEL[m] || m === mode) return;
        mode = m;
        if (m !== "speaking") level = 0;
        host.dataset.orb = m;                            // 排查用：等待/讲解/收听
        if (shown !== LABEL[m]) {
          shown = LABEL[m];
          const el = $("orbText");
          if (el) el.textContent = shown;
        }
      },
      setLevel(v) { level = Math.max(0, Math.min(1, v || 0)); },
      mode() { return mode; },
    };
  })();

  // 大模型在算（读释义、匹配片名、评分）时，光球切成“运算中”：粒子顺时针流动
  function think(on) {
    if (on) { orb.setMode("thinking"); return; }
    if (orb.mode() === "thinking") orb.setMode("idle");
  }
  // 排查/截图用：页面上派发 coach-set-orb 事件就能强切光球状态
  host.addEventListener("coach-set-orb", (e) => { try { orb.setMode(String(e.detail || "")); } catch (err) { /* ignore */ } });

  // ---------- 位置：给面板腾出位置，画面整体缩到左侧，谁也不压谁 ----------
  // 真实播放页里 <video> 外面还套着播放器容器，只缩 video 会留黑边、控件层也不跟着缩，
  // 所以向上找一层“接近视口宽”的容器，缩它。
  function playerBox() {
    const v = findVideo();
    if (!v) return null;
    let el = v;
    for (let i = 0; i < 4 && el; i++) {
      el = el.parentElement;
      if (!el || el === document.body) break;
      const r = el.getBoundingClientRect();
      if (r.width >= window.innerWidth * 0.6) return el;
    }
    return v;
  }

  function isFullscreen() {
    return Boolean(document.fullscreenElement || document.webkitFullscreenElement || document.mozFullScreenElement);
  }

  function rememberVideoStyle(v) {
    if (v.dataset.coachStyle) return;
    v.dataset.coachStyle = JSON.stringify({
      width: v.style.width, maxWidth: v.style.maxWidth, left: v.style.left,
      right: v.style.right, marginLeft: v.style.marginLeft,
      marginRight: v.style.marginRight, objectFit: v.style.objectFit,
      transform: v.style.transform,
    });
  }

  function applyVideoInset(px) {
    const box = playerBox();
    if (!box) return;
    const target = `calc(100vw - ${px}px)`;
    if (box.style.getPropertyValue("width") === target) return;
    rememberVideoStyle(box);
    box.style.setProperty("width", target, "important");
    box.style.setProperty("max-width", target, "important");
    box.style.setProperty("left", "0", "important");
    box.style.setProperty("right", "auto", "important");
    box.style.setProperty("margin-left", "0", "important");
    box.style.setProperty("margin-right", "auto", "important");
    const v = findVideo();
    if (v && v !== box) {
      v.style.setProperty("width", "100%", "important");
      v.style.setProperty("max-width", "100%", "important");
      v.style.setProperty("object-fit", "contain", "important");
    }
  }

  function clearVideoInset() {
    const v = playerBox() || findVideo();
    if (!v || !v.dataset.coachStyle) return;
    const s = JSON.parse(v.dataset.coachStyle);
    const restore = (k, val) => (val ? v.style.setProperty(k, val) : v.style.removeProperty(k));
    restore("width", s.width);
    restore("max-width", s.maxWidth);
    restore("left", s.left);
    restore("right", s.right);
    restore("margin-left", s.marginLeft);
    restore("margin-right", s.marginRight);
    restore("object-fit", s.objectFit);
    restore("transform", s.transform);
    delete v.dataset.coachStyle;
    const inner = findVideo();
    if (inner && inner !== v) {
      inner.style.removeProperty("width");
      inner.style.removeProperty("max-width");
      inner.style.removeProperty("object-fit");
    }
  }

  const GAP = 12;

  function layout() {
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const shell = $("shell");
    shell.style.right = "auto";

    // 宽度按窗口比例走，窄窗口有下限，超宽屏不无限变宽
    const ratio = vw < 1100 ? 0.42 : 0.34;
    const width = Math.round(Math.min(720, Math.max(340, vw * ratio)));
    const closed = shell.classList.contains("closed");
    const fs = isFullscreen();

    if (fs) {
      // 全屏播放器里动容器会黑屏，改成半透明覆盖在右侧
      clearVideoInset();
      shell.style.width = Math.round(Math.min(560, Math.max(320, vw * 0.28))) + "px";
      shell.style.left = Math.max(0, vw - Math.round(Math.min(560, Math.max(320, vw * 0.28)))) - GAP + "px";
    } else {
      if (!closed) applyVideoInset(width + GAP * 2);
      else clearVideoInset();
      shell.style.width = width + "px";
      shell.style.left = Math.max(0, vw - width - GAP) + "px";
    }

    // 窗口矮时收紧留白，避免内容被压扁到看不清
    shell.classList.toggle("compact", vh < 720);
    shell.style.top = (vh < 620 ? 6 : 12) + "px";
    shell.style.bottom = (vh < 620 ? 8 : 76) + "px";
  }

  window.addEventListener("resize", layout);
  setInterval(layout, 2000);

  // 收起后留一个悬浮球，随时能展开回来
  function setCollapsed(closed, persist = true) {
    $("shell").classList.toggle("closed", closed);
    $("toggle").textContent = closed ? "展开" : "收起";
    $("bubble").classList.toggle("show", closed);
    syncBubble();
    if (closed) stopSpeaking();
    if (persist) {
      try {
        chrome.storage.local.set({ coachCollapsed: closed });
      } catch (e) {}
    }
  }

  function syncBubble() {
    $("bubble").classList.toggle("alert", !!state.activeItem);
  }

  shadow.addEventListener("click", (e) => {
    const el = e.target && e.target.closest && e.target.closest("[data-retry],[data-reload],[data-setup],[data-ext],[data-generate]");
    if (!el) return;
    if (el.dataset.ext) {                             // 「插件可更新」chip
      openExtensionsPage();
      return;
    }
    if (el.dataset.setup) {                           // 取消过的人想学时再点回来
      state.gateCanceled = false;
      state.enabled = true;
      ensureProfile().then((picked) => { if (picked) init(); });
      return;
    }
    if (el.dataset.reload) { init(); return; }        // 刷新键：重读片名、重新匹配
    if (el.dataset.generate) {                        // 没生成过这部片：现场生成一份计划
      const box = $("titleFix");
      const name = ((box && box.value) || state.title || "").trim();
      if (!name) { setStatus("先在输入框里写片名，例如 疯狂动物城", true); return; }
      generatePlan(name);
      return;
    }
    const input = shadow.getElementById("titleFix");
    const v = input && input.value.trim();
    if (v) init(v);
  });
  shadow.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && e.target && e.target.id === "titleFix") {
      const v = e.target.value.trim();
      if (v) init(v);
    }
  });

  $("toggle").addEventListener("click", () => setCollapsed(true));
  $("bubble").addEventListener("click", () => setCollapsed(false));
  $("who").addEventListener("click", () => send({ type: "OPEN_OPTIONS" }));

  try {
    chrome.storage.local.get({ coachCollapsed: false }, ({ coachCollapsed }) => {
      if (coachCollapsed) setCollapsed(true, false);
    });
  } catch (e) {}

  // ---------- 语音合成（浏览器原生，无网络依赖） ----------
  let voicesReady = false;
  function loadVoices() {
    if (!window.speechSynthesis) return;
    if (speechSynthesis.getVoices().length) voicesReady = true;
  }
  loadVoices();
  if (window.speechSynthesis) speechSynthesis.onvoiceschanged = loadVoices;

  function pickVoice(langPrefix) {
    const voices = speechSynthesis.getVoices();
    if (!voices.length) return null;
    const prefer = langPrefix === "en"
      ? /Samantha|Ava|Allison|Alex|Google US English|Karen|Daniel/i
      : /Tingting|Meijia|Sinji|Google 普通话|Chinese/i;
    const same = voices.filter((v) => v.lang.replace("_", "-").toLowerCase().startsWith(langPrefix));
    return same.find((v) => prefer.test(v.name)) || same[0] || null;
  }

  const speechLog = [];
  function logSpeech(entry) {
    speechLog.push(entry);
    if (speechLog.length > 6) speechLog.shift();
    try { host.dataset.speech = JSON.stringify(speechLog); } catch (e) { /* ignore */ }
  }

  function speak(text, langPrefix) {
    return new Promise((resolve) => {
      if (!text || !window.speechSynthesis) return resolve();
      const voice = pickVoice(langPrefix);
      if (!voice) {
        logSpeech({ lang: langPrefix, text: String(text).slice(0, 40), skipped: "no-voice" });
        return resolve();                    // 没有对应语音就别用错声音硬读
      }
      try { speechSynthesis.cancel(); } catch { /* ignore */ }
      orb.setMode("speaking");
      const lvTimer = setInterval(() => {
        const t = performance.now() / 1000;
        orb.setLevel(0.5 + 0.28 * Math.sin(t * 6.2) + 0.16 * Math.sin(t * 11.7 + 1.3));
      }, 90);
      const u = new SpeechSynthesisUtterance(text);
      u.voice = voice;
      u.lang = voice.lang;
      u.rate = langPrefix === "zh" ? 0.95 : 0.85;
      u.pitch = 1;
      let done = false;
      let started = false;
      const startedAt = Date.now();
      const finish = () => {
        if (done) return;
        done = true;
        clearInterval(iv);
        logSpeech({ lang: langPrefix, text: String(text).slice(0, 40), ms: Date.now() - startedAt });
        // 句子间留一小段呼吸，别让两句黏在一起
        const gap = /[。！？!?]$/.test(String(text).trim()) ? 320 : 200;
        setTimeout(resolve, gap);
      };
      u.onstart = () => { started = true; };
      // Chrome 有时提前触发 onend（尤其长中文句子），此时声音还在放，不能被它带跑
      u.onend = () => {
        started = true;
        if (speechSynthesis.speaking || speechSynthesis.pending) return;
        finish();
      };
      u.onerror = finish;
      speechSynthesis.speak(u);
      window.__lastUtterance = u;           // 防 GC 导致 onend 丢失

      // 兜底：Chrome 偶尔不触发 onend，也有长句提前 onend。按“还在不在说”判断，
      // 中文按字估、英文按字符估，最长 30s，避免中文释义被腰斩就跳去跟读。
      const budget = Math.min(30000, langPrefix === "zh" ? 2000 + text.length * 320 : 1500 + text.length * 110);
      let waited = 0;
      const iv = setInterval(() => {
        if (done) return;
        waited += 200;
        if (started && !speechSynthesis.speaking && !speechSynthesis.pending) { finish(); return; }
        if (waited >= budget) finish();
      }, 200);
    });
  }

  function stopSpeaking() {
    try { speechSynthesis.cancel(); } catch { /* ignore */ }
  }

  // ---------- 录音 + 静音自动停止 ----------
  async function recordWithVAD() {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    state.recording = true;
    orb.setMode("listening");
    const ctx = new AudioContext();
    if (ctx.state === "suspended") await ctx.resume();
    const source = ctx.createMediaStreamSource(stream);
    const proc = ctx.createScriptProcessor(4096, 1, 1);
    const analyser = ctx.createAnalyser();
    analyser.fftSize = 1024;
    const chunks = [];
    proc.onaudioprocess = (e) => chunks.push(new Float32Array(e.inputBuffer.getChannelData(0)));
    source.connect(analyser);
    source.connect(proc);
    proc.connect(ctx.destination);

    const startedAt = performance.now();
    let spoke = false;
    let silenceSince = 0;
    let frames = 0;
    let voicedFrames = 0;
    let peak = 0;

    await new Promise((resolve) => {
      const timer = setInterval(() => {
        const buf = new Uint8Array(analyser.fftSize);
        analyser.getByteTimeDomainData(buf);
        let sum = 0;
        for (let i = 0; i < buf.length; i++) {
          const d = (buf[i] - 128) / 128;
          sum += d * d;
        }
        const rms = Math.sqrt(sum / buf.length);
        orb.setLevel(rms * 3.2);
        frames += 1;
        if (rms > peak) peak = rms;
        if (rms > 0.02) voicedFrames += 1;
        const now = Date.now();
        if (rms > 0.02) { spoke = true; silenceSince = 0; }
        else if (spoke) {
          if (!silenceSince) silenceSince = now;
          else if (now - silenceSince > 1400) { clearInterval(timer); resolve(); }
        }
        if (performance.now() - startedAt > 20000) { clearInterval(timer); resolve(); }
      }, 120);
    });

    state.recording = false;
    orb.setMode("idle");
    proc.disconnect();
    source.disconnect();
    analyser.disconnect();
    stream.getTracks().forEach((t) => t.stop());
    await ctx.close();

    const length = chunks.reduce((n, c) => n + c.length, 0);
    const merged = new Float32Array(length);
    let offset = 0;
    chunks.forEach((c) => { merged.set(c, offset); offset += c.length; });
    const studyMs = Math.round(performance.now() - startedAt);
    const voicedRatio = frames ? voicedFrames / frames : 0;

    // 本地先判一次「这段录音值不值得送模型」：太短、没声音、全是杂音，直接重录
    let reason = "";
    let hint = "";
    if (studyMs < 500) {
      reason = "too_short";
      hint = "才刚开始就停了，读完这一句再来";
    } else if (peak < 0.03) {
      reason = "silent";
      hint = "没听到声音，大声一点再来";
    } else if (voicedRatio < 0.12) {
      reason = "noisy";
      hint = "只听到零星杂音，靠近一点读";
    }

    return {
      blob: new Blob([encodeWAV(merged, ctx.sampleRate)], { type: "audio/wav" }),
      studyMs,
      spoke,
      voicedRatio,
      quality: { reason, hint },
    };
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

  // ---------- 渲染 ----------
  function renderHeader() {
    const p = state.profile;
    const done = state.items.filter((i) => i.done).length;
    $("title").textContent =
      `${state.plan?.title || "跟读教练"}${state.items.length ? ` · ${done}/${state.items.length} 句` : ""}`;
    if (!p) return;
    const who = state.activeProfile ? `<span class="chip">${escapeHtml(state.activeProfile.name)}</span>` : "";
    const win = state.window
      ? `<span class="chip">今天 ${fmtHms(state.window.start)}–${fmtHms(state.window.end)}</span>`
      : "";
    const ver = state.version;
    const verChip = ver && ver.outdated
      ? '<span class="chip" data-ext="1" style="cursor:pointer">插件可更新 →</span>'
      : ver && ver.behindServer
        ? `<span class="chip" style="color:#ffd28a">后端在跑旧代码 ${escapeHtml(ver.server)}</span>`
        : "";
    $("sub").innerHTML =
      who + `<span class="chip">${p.level_label}</span>${win}${verChip}` +
      `目标 ${p.target_words[0]}-${p.target_words[1]} 词` +
      ` · 每 ${p.interval_minutes} 分钟一句` + (state.note ? ` · ${state.note}` : "");
  }

  function renderNext() {
    const upcoming = state.items
      .filter((i) => !i.done && (!state.activeItem || i.seq > state.activeItem.seq))
      .slice(0, 4);
    $("nextCount").textContent = upcoming.length ? `接下来 ${upcoming.length} 句` : "";
    $("next").innerHTML = upcoming.length
      ? upcoming.map((i) => `<li><span class="t">${fmt(i.start_ms)}</span>
          <span class="txt">${escapeHtml(i.english)}</span></li>`).join("")
      : `<li class="empty">学完啦，换部片或复习错题</li>`;
  }

  function renderHistory() {
    $("history").innerHTML = state.history.length
      ? state.history.slice(0, 6).map((h) => `<li><span class="t">${h.at}</span>
          <span class="txt">${escapeHtml(h.english || "")}</span>
          <span class="sc ${h.passed ? "pass" : "fail"}">${h.score}</span></li>`).join("")
      : `<li class="empty">还没有跟读记录</li>`;
  }

  function escapeHtml(s) {
    return String(s || "").replace(/[&<>"']/g, (c) => (
      { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]
    ));
  }

  function setStatus(text, idle = false) {
    const el = $("status");
    el.textContent = text;
    el.className = "status" + (idle ? " idle" : "");
  }

  function showCard(item) {
    $("progress").textContent = `第 ${item.seq} / ${state.items.length} 句 · ${fmt(item.start_ms)}`;
    $("en").innerHTML = highlight(item.english, item.focus_words);
    $("zh").textContent = item.chinese || "";
    $("badges").innerHTML = "";
    $("grammar").innerHTML = "";
    $("result").className = "result";
    $("record").disabled = true;
    $("record").textContent = "重读一遍";
    $("card").classList.remove("hidden");
    $("shell").classList.add("busy");
    $("idle").classList.add("hidden");
    renderNext();
    loadBrief(item);
    syncBubble();
  }

  async function loadBrief(item) {
    think(true);
    const brief = await send({ type: "BRIEF", itemId: item.id });
    think(false);
    if (!brief || !brief.ok || state.activeItem !== item) return;
    const d = brief.data;
    state.briefs[item.id] = d;
    const badges = [];
    if (item.is_review) badges.push('<span class="rev">复习</span>');
    if (d.cefr) badges.push(`<span>${escapeHtml(d.cefr)}</span>`);
    if (d.ielts) badges.push(`<span>雅思 ${escapeHtml(d.ielts)}</span>`);
    if ((d.gre_words || []).length) badges.push(`<span class="gre">GRE ${escapeHtml(d.gre_words.join(" / "))}</span>`);
    (d.words || []).slice(0, 4).forEach((w) => {
      badges.push(`<span>${escapeHtml(w.word)} ${escapeHtml(simpleMeaning(w.meaning))}</span>`);
    });
    $("badges").innerHTML = badges.join("");
    $("grammar").innerHTML = (d.grammar || [])
      .slice(0, 2).map((g) => `<div><b>${escapeHtml(g.point)}</b>：${escapeHtml(g.explain)}</div>`).join("");
  }

  function hideCard() {
    state.activeItem = null;
    state.running = false;
    $("card").classList.add("hidden");
    $("shell").classList.remove("busy");
    renderNext();
    syncBubble();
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

  // ---------- 一次完整学习循环 ----------
  const GRADE_TEXT = {
    retry: "还差一点", pass: "通过", good: "很好", perfect: "完美",
  };

  // 面向小朋友的完整播报：中文讲解用 zh 声线，英文原文/单词用 en 声线，不要混着读
  const sayZh = (text) => speak(text, "zh");
  const sayEn = (text) => speak(text, "en");
  const tidyZh = (t) => String(t || "").replace(/[「」“”《》"]/g, "").trim();
  // 从 focus_word / corrections 里挑出「这句里真实存在的英文词」，用来做发音示范
  const demoWords = (d, item) => {
    const out = [];
    const text = String((item && item.english) || "");
    const add = (w) => {
      const word = String(w || "").replace(/[^A-Za-z'-]/g, "");
      if (word.length < 2) return;
      if (!new RegExp(`\\b${word.replace(/[-']/g, "\\$&")}\\b`, "i").test(text)) return;
      if (out.some((x) => x.toLowerCase() === word.toLowerCase())) return;
      out.push(word);
    };
    if (d.focus_word) add(d.focus_word);
    (d.corrections || []).forEach((c) => {
      const t = `${c.detail || ""} ${c.tip || ""}`;
      (t.match(/[A-Za-z][A-Za-z'-]+/g) || []).forEach(add);
    });
    return out.slice(0, 3);
  };

  const feedbackText = (d) => String((d && d.overall_feedback) || "").trim();

  const shortTip = (d) => {
    const c = (d.corrections || [])[0];
    const raw = c ? String(c.tip || c.detail || "") : "";
    return raw.replace(/[。，,！!？?；;：:、]/g, " ").replace(/\s+/g, " ").trim().slice(0, 26);
  };

  const WORD_PASS = 60;

  // 先学单词：每个词先听示范，再跟读，最多两遍，全部过完才进整句
  const isSessionGone = (msg) => /会话不存在|session .*not .*found/i.test(String(msg || ""));

  // 会话在库里没了（清过数据 / 换了 db / 服务重装）：静默重建，把进度按 id 并回本地
  async function restartSession() {
    if (!state.planId) return false;
    const s = await send({ type: "START_SESSION", planId: state.planId });
    if (!s || !s.ok) return false;
    state.sessionId = s.data.session_id;
    const byId = new Map(state.items.map((i) => [i.id, i]));
    (s.data.items || []).forEach((it) => {
      const old = byId.get(it.id);
      if (old) Object.assign(old, it);
      else state.items.push(it);
    });
    renderNext();
    return true;
  }

  // 一个词只念一个义项：模型偶尔还会给「猎物；被捕食的动物」，这里再兜一层
  const simpleMeaning = (m) => {
    const t = String(m || "").trim();
    if (!t) return "";
    if (/电影里(指|是|说)/.test(t)) return t;
    return t.split(/[；;]/)[0].trim();
  };

  async function drillWords(item, alive) {
    const brief = state.briefs[item.id];
    const words = ((brief && brief.words) || [])
      .filter((w) => w && w.word)
      .slice(0, 3);
    if (!words.length) return true;

    for (let i = 0; i < words.length; i++) {
      if (!alive()) return false;
      const w = words[i];
      const mean = simpleMeaning(w.meaning);
      const meaning = mean ? `（${mean}）` : "";
      setStatus(`单词 ${i + 1}/${words.length}：${w.word}${meaning}`);
      await sayEn(w.word);
      if (!alive()) return false;
      if (mean) {
        // 词义已经带“电影里指…通常指…”这种对比时，直接念，别再加“意思是”套一层
        const m = tidyZh(mean);
        await sayZh(/电影里(指|是|说)|电影中指/.test(m) ? `${m}。` : `意思是，${m}。`);
        if (!alive()) return false;
      }
      await sayZh("跟我读一遍。");
      if (!alive()) return false;

      let ok = false;
      let miss = 0;
      for (let t = 0; t < 2 && !ok && miss < 3; t++) {
        setStatus(`跟我读：${w.word}${t ? "（再来一次）" : ""}`);
        await sleep(400);
        if (!alive()) return false;

        let rec;
        try {
          rec = await recordWithVAD();
        } catch (err) {
          failStop("麦克风不可用，点“重读一遍”手动重试");
          return false;
        }
        if (!alive()) return false;

        if (rec.quality.reason) {
          miss += 1;
          t -= 1;                       // 无效录音不占用跟读次数
          setStatus(rec.quality.hint);
          await sayZh(rec.quality.hint);
          if (!alive()) return false;
          continue;
        }

        setStatus(`评分中：${w.word}`);
        const payload = {
          type: "SUBMIT_WORD",
          sessionId: state.sessionId,
          planItemId: item.id,
          word: w.word,
          studyMs: rec.studyMs,
          voicedRatio: rec.voicedRatio,
          audioBase64: toBase64(new Uint8Array(await rec.blob.arrayBuffer())),
        };
        think(true);
        let resp = await send(payload);
        if (!alive()) return false;
        if (resp && !resp.ok && isSessionGone(resp.error) && await restartSession()) {
          resp = await send({ ...payload, sessionId: state.sessionId });   // 会话重建后补一次
          if (!alive()) return false;
        }
        think(false);
        if (resp && resp.ok && resp.data && resp.data.session_id) state.sessionId = resp.data.session_id;
        if (!resp || !resp.ok) {
          // 单词判分失败不该卡住整节课：提示一下，跳过这个词继续
          setStatus("单词评分失败（" + String(resp?.error || "本地服务无响应").slice(0, 40) + "），先跳过", true);
          break;
        }
        const d = resp.data;
        if (d.invalid) {
          miss += 1;
          t -= 1;
          const hint = d.overall_feedback || "没听清，再读一遍";
          setStatus(hint);
          await sayZh(hint);
          if (!alive()) return false;
          continue;
        }
        ok = d.passed;
        if (ok) {
          setStatus(`单词 ${w.word}：${d.score} 分 ✓`);
          await sayZh("非常棒。");
          if (!alive()) return false;
        } else {
          const fix = (d.corrections || [])[0];
          setStatus(`单词 ${w.word}：${d.score} 分 —— ${fix ? (fix.tip || fix.detail) : "再清晰一点"}`);
          await sayZh("让我们再试一次。");
          if (!alive()) return false;
          await sayZh("听我读一遍。");
          if (!alive()) return false;
          await sayEn(w.word);                 // 失败后一定有正确发音范例
          if (!alive()) return false;
          await sayZh("跟我读。");
          if (!alive()) return false;
        }
      }
      await sleep(400);
    }
    return true;
  }

  async function runCycle(item) {
    const token = ++state.cycleToken;
    state.running = true;
    $("record").disabled = true;
    $("result").className = "result";

    const alive = () => token === state.cycleToken && state.activeItem === item;

    if (item.is_review) {
      // 到期复习：先提醒一句「之前学过」，别让孩子以为是新句子
      setStatus("这句我们之前学过…");
      await sayZh("这句我们之前学过，还记得吗？");
      if (!alive()) return;
    }
    setStatus("暂停一下…");
    // 拆词结果可能还没回来，先等它，再进入单词阶段
    if (!state.briefs[item.id]) await loadBrief(item);
    if (!alive()) return;

    const wordsDone = await drillWords(item, alive);
    if (!alive() || !wordsDone) return;

    setStatus("我们现在学习下整句…");
    await sayZh("我们现在学习下整句。");
    if (!alive()) return;
    await sayEn(item.english);
    if (!alive()) return;
    // 念完英文直接念中文，不再加“这句话的意思是”这层过渡
    const brief = state.briefs[item.id] || {};
    const trimTail = (x) => x.replace(/[。！？!?\s]+$/, "");
    const literal = trimTail(String(brief.literal || "").trim());
    const note = trimTail(String(brief.movie_note || "").trim()
      .replace(/^(其实|就是)?(是指|指的是|意思是|指)/, ""));
    if (literal && note) {
      await sayZh(`原义是${tidyZh(literal)}，电影里用来表达${tidyZh(note)}。`);
      if (!alive()) return;
    } else if (item.chinese) {
      await sayZh(tidyZh(item.chinese));
      if (!alive()) return;
    }

    setStatus("整句跟读一下…");
    await sayZh("整句跟读一下。");
    if (!alive()) return;
    await sayEn(item.english);
    if (!alive()) return;

    let valid = 0;         // 有效跟读次数（杂音/没念完不算），最多两次
    let miss = 0;
    let last = null;
    while (valid < 2 && miss < 3) {
      setStatus(valid === 0 ? "整句跟读，读完停一下" : "再读一遍，读完停一下");
      await sleep(valid === 0 ? 500 : 300);
      if (!alive()) return;

      let rec;
      try {
        rec = await recordWithVAD();
      } catch (err) {
        failStop("麦克风不可用，点“重读一遍”手动重试");
        return;
      }
      if (!alive()) return;

      // 本地判定：录音太短 / 没声音 / 全是杂音 —— 不送模型、不记学习结果，也不算一次跟读
      if (rec.quality.reason) {
        miss += 1;
        setStatus(rec.quality.hint);
        await sayZh(rec.quality.hint);
        if (!alive()) return;
        continue;
      }

      setStatus("评分中，几秒就好…");
      const payload = {
        type: "SUBMIT_ATTEMPT",
        sessionId: state.sessionId,
        planItemId: item.id,
        studyMs: rec.studyMs,
        voicedRatio: rec.voicedRatio,
        audioBase64: toBase64(new Uint8Array(await rec.blob.arrayBuffer())),
      };
      think(true);
      let resp = await send(payload);
      if (!alive()) return;
      if (resp && !resp.ok && isSessionGone(resp.error) && await restartSession()) {
        resp = await send({ ...payload, sessionId: state.sessionId });     // 会话重建后补一次
        if (!alive()) return;
      }
      think(false);
      if (resp && resp.ok && resp.data && resp.data.session_id) state.sessionId = resp.data.session_id;
      if (!resp || !resp.ok) {
        failStop("评分失败：" + (resp?.error || "未知错误") + "，点重读再试");
        return;
      }

      const d = resp.data;
      // 后端判定：听到的内容和这句对不上、或没念完 —— 同样不计分、不记录
      if (d.invalid) {
        miss += 1;
        const hint = d.overall_feedback || "没听清，再来一次";
        setStatus(hint);
        await sayZh(hint);
        if (!alive()) return;
        if (d.invalid_reason === "not_finished") {
          await sayEn(item.english);
          if (!alive()) return;
        }
        continue;
      }

      valid += 1;
      last = d;
      renderResult(d, item);
      if (d.passed) break;                 // 过了就收工，不折腾第二遍
      if (valid < 2) {
        // 第一遍没过：把反馈和示范念完，循环里直接接第二遍录音，不用用户点按钮
        setStatus("看看哪里可以更好…");
        await sayCorrections(d, item);
        if (!alive()) return;
      }
    }

    if (!last) {
      failStop("没听清，点“重读一遍”再来");
      return;
    }

    if (last.passed) {
      item.done = true;
      renderHeader();
      setStatus("通过，继续看电影", true);
      const fb = feedbackText(last);
      if (fb) {
        await sayZh(fb);
        if (!alive()) return;
      }
      for (const w of demoWords(last, item)) {
        if (!alive()) return;
        await sayEn(w);
        await sleep(120);
      }
    } else {
      // 两遍都没过，不再拖节奏，先放回电影
      setStatus("练了两遍，先继续看电影", true);
    }
    if (!alive()) return;
    await sayZh("继续欣赏电影吧。");
    if (!alive()) return;
    hideCard();
    replayLine(item);      // 学完再听一次电影里的原话
  }

  // 学完这一句后跳回句首，把电影原声重放一遍：学过 → 再听真人怎么说，闭环
  function replayLine(item) {
    const v = findVideo();
    if (!v || !item || item.start_ms == null) { resumeVideo(); return; }
    const from = Math.max(0, (item.start_ms + (state.offsetMs || 0) - 300) / 1000);
    try { v.currentTime = from; } catch (e) { /* 直播流不能 seek，直接接着放 */ }
    v.play().catch(() => {});
  }

  // 只把评分渲染到面板上；说话由 runCycle 顺序 await，才能自动接下一遍录音
  function renderResult(d, item) {
    const passed = d.passed;
    $("result").className = "result show";
    $("scoreNum").textContent = d.score;
    $("scoreNum").className = "scoreNum " + (passed ? "pass" : "fail");
    $("scoreTag").textContent = (GRADE_TEXT[d.grade] || "") + (passed ? " · 已通过" : " · 需要再练");
    $("dims").innerHTML =
      `准确 ${d.accuracy} · 流利 ${d.fluency} · 发音 ${d.pronunciation} · 语调 ${d.prosody}`;
    const fixes = (d.corrections || []).slice(0, 3);
    const cut = (t, n) => {
      t = String(t || "");
      return t.length > n ? t.slice(0, n) + "…" : t;
    };
    $("corrections").innerHTML = fixes
      .map((c) => `<div><b>${escapeHtml(cut(c.detail || c.type || "注意", 80))}</b>${c.tip ? " —— " + escapeHtml(cut(c.tip, 40)) : ""}</div>`)
      .join("");
    $("feedback").textContent = d.overall_feedback || "";

    // 学习要点：以本次评分返回的难度/语法为准补全
    if (d.level && d.level.cefr) {
      const badges = [`<span>${escapeHtml(d.level.cefr)}</span>`];
      if (d.level.ielts) badges.push(`<span>雅思 ${escapeHtml(d.level.ielts)}</span>`);
      if ((d.level.gre_words || []).length) {
        badges.push(`<span class="gre">GRE ${escapeHtml(d.level.gre_words.join(" / "))}</span>`);
      }
      (d.words || []).slice(0, 4).forEach((w) => {
        badges.push(`<span>${escapeHtml(w.word)} ${escapeHtml(simpleMeaning(w.meaning))}</span>`);
      });
      $("badges").innerHTML = badges.join("");
      $("grammar").innerHTML = (d.grammar || []).slice(0, 2)
        .map((g) => `<div><b>${escapeHtml(g.point)}</b>：${escapeHtml(g.explain)}</div>`).join("");
    }

    if (d.complete !== false) {
      state.history.unshift({
        at: formatNow(),
        english: item.english,
        score: d.score,
        passed: passed,
      });
      renderHistory();
    }
  }

  // 没过时念：原句反馈 → 该补的词各念一遍 → 听我读一遍完整句子 → 整句 → 你来试一次
  async function sayCorrections(d, item) {
    const fb = feedbackText(d) || "让我们再试一次。";
    const words = demoWords(d, item);
    await sayZh(fb);
    for (const w of words) {
      await sayEn(w);
      await sleep(120);
    }
    await sayZh("听我读一遍完整句子。");
    await sayEn(item.english);
    await sayZh("你来试一次。");
  }

  function formatNow() {
    const d = new Date();
    return `${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")} ` +
      d.toTimeString().slice(0, 5);
  }

  // 出错时统一恢复按钮，否则 state.running 卡住会让“重读一遍”点了没反应
  const failStop = (msg) => {
    if (msg) setStatus(msg, true);
    state.running = false;
    $("record").disabled = false;
    $("record").textContent = "重读一遍";
  };

  const setOffset = (delta) => {
    state.offsetManual = true;
    state.offsetMs = Math.max(-5000, Math.min(5000, (state.offsetMs || 0) + delta));
    $("offVal").textContent = (state.offsetMs > 0 ? "+" : "") + (state.offsetMs / 1000).toFixed(1) + "s";
    setStatus(
      state.offsetMs === 0
        ? "字幕偏移已归零"
        : `学习点按字幕${state.offsetMs > 0 ? "延后" : "提前"} ${Math.abs(state.offsetMs / 1000).toFixed(1)}s 触发`,
      true
    );
    if (state.planId) {
      try {
        chrome.storage.local.set({ [`offset:${state.planId}`]: state.offsetMs, [`manual:${state.planId}`]: 1 });
      } catch (e) { /* ignore */ }
    }
  };

  $("offBack").addEventListener("click", () => setOffset(-500));
  $("offFwd").addEventListener("click", () => setOffset(500));

  $("record").addEventListener("click", async () => {
    if (!state.activeItem || state.running) return;
    try {
      await runCycle(state.activeItem);
    } catch (err) {
      setStatus("出错：" + (err?.message || err), true);
      $("record").disabled = false;
    }
  });

  $("skip").addEventListener("click", () => {
    state.cycleToken += 1;
    state.running = false;
    stopSpeaking();
    hideCard();
    resumeVideo();
  });

  function resumeVideo() {
    const v = findVideo();
    if (v) v.play().catch(() => {});
  }

  // ---------- 自动字幕对齐 ----------
  // 思路：播放时盯住画面下方的字幕文本，一旦某句字幕出现，就记下当时的 video.currentTime，
  // 与这句在学习计划里的 start_ms 相减，多个样本取中位数，就是这部片的字幕偏移。
  // 找不到字幕（平台没开字幕/结构不认识）就静默放弃，手动按钮照旧可用。
  const autoCalib = { samples: [], lastScan: 0, lastSeen: "", emptyT: null, applied: false, miss: 0 };

  const normText = (t) => String(t || "").replace(/[\s\p{P}]/gu, "").toLowerCase();

  function zhSim(a, b) {
    if (!a || !b) return 0;
    const A = new Set(a.split(""));
    const B = new Set(b.split(""));
    let hit = 0;
    A.forEach((c) => { if (B.has(c)) hit += 1; });
    return hit / Math.max(A.size, B.size);
  }

  // 用「时间接近 + 文字相似」双重条件锁定是哪一句，避免繁体/简体差异导致误配
  function matchCue(text, t) {
    const n = normText(text);
    if (n.length < 2) return null;
    let best = null;
    let bestScore = 0;
    for (const it of state.items) {
      if (Math.abs(t - it.start_ms) > 25000) continue;   // 只在这句附近找
      const zh = normText(it.chinese);
      const en = normText(it.english);
      let score = 0;
      if (zh && (zh === n || zh.includes(n) || n.includes(zh))) score = 1;
      else if (zh) score = zhSim(zh, n) * 0.9;
      if (!score && en && (en === n || en.includes(n) || n.includes(en))) score = 0.95;
      if (score > bestScore) { bestScore = score; best = it; }
    }
    return bestScore >= 0.55 ? best : null;
  }

  function subtitleHost() {
    const v = findVideo();
    if (!v) return null;
    let el = v;
    for (let i = 0; i < 3 && el && el.parentElement; i += 1) el = el.parentElement;
    return el || document.body;
  }

  // 以视频画面矩形为准判断“这是不是字幕”：在画面下半部、水平不出画面、字号不大、文本短
  function isCueNode(el, vb) {
    const t = (el.textContent || "").trim();
    if (t.length < 2 || t.length > 60) return false;
    const b = el.getBoundingClientRect();
    if (!b.width || !b.height) return false;
    if (b.top < vb.top + vb.height * 0.5) return false;
    if (b.bottom > vb.bottom + 120) return false;
    if (b.left < vb.left - 60 || b.right > vb.right + 60) return false;
    if (b.height > 90) return false;
    const fs = parseFloat(getComputedStyle(el).fontSize) || 16;
    return fs <= 36;
  }

  function currentCueText() {
    const v = findVideo();
    if (!v) return "";
    const vb = v.getBoundingClientRect();
    if (vb.width < 200 || vb.height < 120) return "";
    const host = subtitleHost() || document.body;

    // 先按常见类名找，找不到再退回扫描画面附近的 div/span
    const named = Array.from(host.querySelectorAll(
      '[class*="subtitle"],[class*="Subtitle"],[class*="caption"],[class*="Caption"]'
    ));
    for (const el of named) {
      if (el.children.length) continue;
      if (isCueNode(el, vb)) return (el.textContent || "").trim();
    }
    const nodes = Array.from(host.querySelectorAll("div,span,p")).slice(0, 400);
    let best = "";
    for (const el of nodes) {
      if (el.children.length) continue;
      if (!isCueNode(el, vb)) continue;
      const t = (el.textContent || "").trim();
      if (t.length > best.length) best = t;
    }
    return best;
  }

  function scanSubtitle() {
    if (!state.items.length || !state.planId) return;
    // 一直找不到字幕就把扫描频率降到 2s 一次，别白烧 CPU
    if (Date.now() - autoCalib.lastScan < (autoCalib.miss > 20 ? 2000 : 250)) return;
    autoCalib.lastScan = Date.now();
    const v = findVideo();
    if (!v || v.paused) return;

    const text = currentCueText();
    const tNow = v.currentTime * 1000;
    if (!text) { autoCalib.emptyT = tNow; autoCalib.miss += 1; return; }   // 记下“这一刻还没字幕”，用来插值
    autoCalib.miss = 0;
    if (text === autoCalib.lastSeen) return;
    autoCalib.lastSeen = text;

    // 字幕真正出现的时刻在两轮扫描之间，取「上次空 → 本次有」的中点，误差降到 ±125ms
    const appearAt = autoCalib.emptyT != null && tNow - autoCalib.emptyT > 0 && tNow - autoCalib.emptyT <= 1200
      ? (autoCalib.emptyT + tNow) / 2
      : tNow;
    autoCalib.emptyT = null;

    const item = matchCue(text, tNow);
    if (!item) return;
    const delta = appearAt - item.start_ms;
    if (Math.abs(delta) > 8000) return;
    autoCalib.samples.push(delta);
    if (autoCalib.samples.length > 12) autoCalib.samples.shift();
    applyAutoOffset();
  }

  function applyAutoOffset() {
    if (state.offsetManual || !state.planId || autoCalib.samples.length < 3) return;
    const arr = autoCalib.samples.slice().sort((a, b) => a - b);
    const median = arr[Math.floor(arr.length / 2)];
    if (Math.abs(median) < 700) return;                  // 差得不多就别折腾
    const value = Math.max(-5000, Math.min(5000, Math.round(median / 100) * 100));
    if (Math.abs(value - state.offsetMs) < 200) return;        // 抖动小于 0.2s 就别改了
    state.offsetMs = value;
    $("offVal").textContent = (value > 0 ? "+" : "") + (value / 1000).toFixed(1) + "s";
    try { chrome.storage.local.set({ [`offset:${state.planId}`]: value }); } catch (e) { /* ignore */ }
    setStatus(`已按字幕自动校准 ${value > 0 ? "+" : ""}${(value / 1000).toFixed(1)}s（${arr.length} 句样本）`, true);
  }

  // 续播：把进度条挪到上次学到的位置（只往前跳，别把用户自己拖回的位置覆盖掉）
  function seekToPosition(ms) {
    if (!ms) return;
    const target = ms / 1000;
    const trySeek = (left) => {
      const v = findVideo();
      if (!v) {
        if (left > 0) setTimeout(() => trySeek(left - 1), 500);
        return;
      }
      if (Math.abs(v.currentTime - target) < 2) return;
      try {
        v.currentTime = target;
        state.lastT = target * 1000;
      } catch (e) { /* 有些播放器不让直接改，忽略 */ }
    };
    trySeek(20);
  }

  // ---------- 时间轴触发 ----------
  const TAIL_MS = 350;          // 句尾留一点余量，保证最后一个词的原声放完

  function tick() {
    const v = findVideo();
    if (!v) return;
    if (!state.enabled || !state.items.length || state.activeItem) {
      state.lastT = v.currentTime * 1000;
      return;
    }
    const t = v.currentTime * 1000;
    const prev = state.lastT == null ? t : state.lastT;
    state.lastT = t;
    const jumped = Math.abs(t - prev) > 2000;   // 拖动进度条，不当作“跨过句尾”
    scanSubtitle();                             // 顺手采一条字幕样本，用于自动校准

    // 拖了进度条：按新的位置重算「哪些句子已经放过去了」。
    // 往前拖不会把中间所有句子永久判死（拖回去还能学），往后拖也不用等 15 秒补触发。
    if (jumped) {
      const off = state.offsetMs || 0;
      state.triggered = new Set(
        state.items.filter((i) => i.end_ms + off < t - 5000).map((i) => i.id)
      );
    }

    // 到今天的时长上限：暂停、收尾（学习卡正在弹时不打断，等这一句学完）
    if (state.window && !state.windowDone && !state.activeItem &&
        t >= state.window.end + (state.offsetMs || 0)) {
      state.windowDone = true;
      v.pause();
      finishWindow();
      return;
    }

    const fire = (item) => {
      state.triggered.add(item.id);
      state.activeItem = item;
      v.pause();
      if ($("shell").classList.contains("closed")) setCollapsed(false, false);
      showCard(item);
      runCycle(item);
    };

    // 每半秒把运行状态挂到 DOM 上，方便排查
    if (!state.lastHint || Date.now() - state.lastHint > 500) {
      state.lastHint = Date.now();
      const next = state.items.find((i) => !i.done && !state.triggered.has(i.id));
      // 播放中不再显示“下一句还有多久”，只留光球；整部都学完了才提示一句
      if (!next && !state.activeItem) {
        $("idle").classList.remove("hidden");
        $("idle").textContent = "这部片的句子都学过了";
      }
      host.dataset.debug = JSON.stringify({
        t: Math.round(t / 1000), prev: Math.round(prev / 1000), jumped,
        videos: document.querySelectorAll("video").length,
        items: state.items.length, active: state.activeItem && state.activeItem.id,
        next: next && next.id, paused: v.paused,
        offset: Math.round((state.offsetMs || 0) / 100) / 10,
        calib: autoCalib.samples.length, calibManual: state.offsetManual,
        orb: orb.mode(),
      });
    }

    let lateItem = null;
    let lateStart = 0;
    for (const item of state.items) {
      if (item.done || state.triggered.has(item.id)) continue;
      // 只在今天这一段里学习：窗口外的句子不打断观影
      if (state.window) {
        const endAt = item.end_ms + (state.offsetMs || 0);
        if (endAt > state.window.end) continue;
        if (endAt < state.window.start - 1000) { state.triggered.add(item.id); continue; }
      }
      // 让电影把这句原声完整放完，放到句尾（下一句开口）的那一下再暂停，
      // 这样孩子先听到真人对白，再跟着学，不会把台词拦腰截断。
      // TAIL 是留给尾音的一点余量；state.offsetMs 是这部片的字幕偏移。
      const endAt = item.end_ms + (state.offsetMs || 0) + TAIL_MS;
      const crossed = !jumped && prev < endAt && t >= endAt && t - endAt <= 5000;
      const inside = !jumped && t >= endAt && t <= endAt + 1200;
      if (crossed || inside) {
        fire(item);
        return;
      }
      // 补触发：计划还没加载完、页面卡顿或 tick 被节流时会错过句尾那个瞬间，
      // 只要还没播远就补上，别让这一句永远学不到
      if (!jumped && t > endAt && t - endAt <= 15000) {
        if (endAt > lateStart) { lateStart = endAt; lateItem = item; }
      }
    }
    if (lateItem) fire(lateItem);
  }

  setInterval(tick, 250);

  // ---------- 初始化 ----------
  // 爱奇艺这类 SPA 刚打开时标题是「爱奇艺」「正版视频」，等画面真的出来再读片名
  async function waitForTitle(override) {
    if (override) return;
    const t0 = Date.now();
    while (Date.now() - t0 < 12000) {
      const v = findVideo();
      const ready = Boolean(v && v.readyState >= 2 && (v.videoWidth > 0 || v.currentTime > 0));
      if (ready) return;                                 // 画面已经出来了，标题基本就是片名
      const cands = titleCandidates();
      // 页面加载完、标题也已经不是站点名：不用再等
      if (cands.length && document.readyState === "complete" && Date.now() - t0 > 1200) return;
      if (Date.now() - t0 > 8000) return;
      await new Promise((r) => setTimeout(r, 400));
    }
  }

  // ---------- 学习者档案 ----------
  // 一台机器多份档案：首次使用（或当前没选人）弹设置卡片，选谁就把 profileId 存到本地，
  // 之后每个 API 请求都会带上 X-Profile-Id，后端按档案隔离计划、记录和 MA 会话。
  async function fetchProfiles() {
    const r = await send({ type: "PROFILE_LIST" });
    return r && r.ok ? (r.data || []) : null;
  }

  function openGate(profiles) {
    return new Promise((resolve) => {
      const gate = $("gate");
      const listEl = $("gateList");
      const formEl = $("gateForm");
      const submit = $("gateSubmit");
      let items = profiles.slice();
      let creating = items.length === 0;

      // 选人卡片不能把人困住：按钮 / Esc / 点卡片外面都能退出
      const close = (picked) => {
        gate.classList.add("hidden");
        document.removeEventListener("keydown", onKey, true);
        gate.removeEventListener("mousedown", onBackdrop);
        resolve(picked || null);
      };
      const onKey = (e) => {
        if (e.key === "Escape") {
          e.preventDefault();
          close(null);
        }
      };
      const onBackdrop = (e) => {
        if (e.target === gate) close(null);
      };
      $("gateClose").textContent = items.length ? "先不选" : "今天先不学";
      $("gateClose").onclick = () => close(null);
      document.addEventListener("keydown", onKey, true);
      gate.addEventListener("mousedown", onBackdrop);

      const setCreating = (on) => {
        creating = on;
        formEl.style.display = on ? "" : "none";
        submit.textContent = on ? "创建并开始" : "新建学习者";
        if (!on) renderList();
      };

      const renderList = () => {
        if (!items.length) { listEl.innerHTML = ""; return; }
        listEl.innerHTML = items.map((it) => `<button data-pid="${it.id}">
            <span>${escapeHtml(it.name)}</span>
            <em>${escapeHtml(it.level_label)} · ${it.plan_count} 部计划</em>
          </button>`).join("");
        listEl.querySelectorAll("button").forEach((btn) => {
          btn.addEventListener("click", async () => {
            const pid = Number(btn.dataset.pid);
            await send({ type: "PROFILE_SELECT", profileId: pid });
            const picked = items.find((x) => x.id === pid);
            close(picked);
          });
        });
      };

      $("gateTitle").textContent = items.length ? "今天是谁来学？" : "先认识一下";
      $("gateHint").textContent = items.length
        ? "选一个学习者，学习计划和记录都是各自分开的。"
        : "一台电脑可以给多个小朋友各建一份档案，学习计划和记录互不干扰。";
      $("gateErr").textContent = "";
      setCreating(creating);
      renderList();
      gate.classList.remove("hidden");

      $("pLevels").querySelectorAll("button").forEach((btn) => {
        btn.addEventListener("click", () => {
          $("pLevels").querySelectorAll("button").forEach((b) => b.classList.remove("on"));
          btn.classList.add("on");
        });
      });

      $("gateManage").onclick = () => send({ type: "OPEN_OPTIONS" });
      $("gateRefresh").onclick = async () => {
        const fresh = await fetchProfiles();
        if (!fresh) { $("gateErr").textContent = "连不上本地服务，先启动后端"; return; }
        items = fresh;
        $("gateTitle").textContent = items.length ? "今天是谁来学？" : "先认识一下";
        setCreating(items.length === 0);
        renderList();
      };

      submit.onclick = async () => {
        if (!creating) { setCreating(true); return; }
        const name = ($("pName").value || "").trim();
        const ageRaw = ($("pAge").value || "").trim();
        if (!name) { $("gateErr").textContent = "先填个昵称吧"; $("pName").focus(); return; }
        const level = $("pLevels").querySelector("button.on")?.dataset.level || "beginner";
        const payload = { name, english_level: level };
        if (ageRaw) payload.age = Number(ageRaw);
        submit.disabled = true;
        submit.textContent = "创建中…";
        const r = await send({ type: "PROFILE_CREATE", profile: payload });
        submit.disabled = false;
        submit.textContent = "创建并开始";
        if (!r || !r.ok) { $("gateErr").textContent = (r && r.error) || "创建失败，稍后再试"; return; }
        await send({ type: "PROFILE_SELECT", profileId: r.data.id });
        close(r.data);
      };
    });
  }

  // 版本对齐：插件 / 后端协议必须对得上，落后就提示去重新加载插件
  function cmpVer(a, b) {
    const pa = String(a || "0").split(/[.+-]/).map((x) => parseInt(x, 10) || 0);
    const pb = String(b || "0").split(/[.+-]/).map((x) => parseInt(x, 10) || 0);
    for (let i = 0; i < Math.max(pa.length, pb.length); i += 1) {
      const d = (pa[i] || 0) - (pb[i] || 0);
      if (d) return d > 0 ? 1 : -1;
    }
    return 0;
  }

  function openExtensionsPage() {
    return send({ type: "OPEN_EXTENSIONS" });
  }

  // Edge 的扩展管理页是 edge://extensions，文案里别硬写 chrome://（用户会照着输）
  function extensionsUrl() {
    const ua = navigator.userAgent;
    if (/\bEdg\//.test(ua)) return "edge://extensions";
    if (/\bOPR\//.test(ua)) return "opera://extensions";
    return "chrome://extensions";
  }

  async function fetchVersion() {
    const r = await send({ type: "VERSION" });
    if (!r || !r.ok || !r.data) return null;
    const mine = chrome.runtime.getManifest().version;
    const min = r.data.min_extension_version || "0.0.0";
    const rec = r.data.recommended_extension_version || min;
    const server = r.data.server_version || "";
    return {
      mine, min, rec, server,
      blocked: cmpVer(mine, min) < 0,
      outdated: cmpVer(mine, rec) < 0,
      behindServer: !!server && cmpVer(mine, server) > 0,
    };
  }

  function showVersionCard(info) {
    return new Promise((resolve) => {
      const gate = $("verGate");
      $("verWho").textContent =
        `当前插件 ${info.mine}，后端 ${info.server || "?"} 要求插件至少 ${info.min}。` +
        "插件和后端的接口对不上，这一版先不学习。";
      $("verHow").innerHTML =
        "更新方法：<br>" +
        `1. 点下面的「打开扩展管理页」（或手动在地址栏输入 <b>${extensionsUrl()}</b>）；<br>` +
        "2. 找到「AI 英语跟读教练」，点卡片右下角的刷新按钮；<br>" +
        "3. 回到这个页面按 F5 刷新。";
      $("verErr").textContent = "";
      const close = (value) => {
        gate.classList.add("hidden");
        resolve(value);
      };
      $("verOpen").onclick = async () => {
        const r = await openExtensionsPage();
        if (r && r.ok) {
          $("verErr").textContent = "";
          close("opened");
        } else {
          $("verErr").textContent = `浏览器没让自动打开：请复制 ${extensionsUrl()} 到地址栏，回车后点插件的刷新按钮。`;
        }
      };
      $("verSkip").onclick = () => close("skip");
      gate.classList.remove("hidden");
    });
  }

  // 今天这一段：从上次没学完的那句开始，家长选的时长决定看到哪
  const fmtHms = (ms) => {
    const s = Math.max(0, Math.round((ms || 0) / 1000));
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    const sec = s % 60;
    const two = (n) => String(n).padStart(2, "0");
    return `${two(h)}:${two(m)}:${two(sec)}`;
  };

  function openStartCard(info) {
    return new Promise((resolve) => {
      const gate = $("startGate");
      const durs = $("startDurs");
      const line = $("startLine");
      const hint = $("startHint");
      const profile = info.profile;
      let minutes = Number(info.minutes || 30);
      const hasResume = Number(info.resumeMs) > 0;

      const paint = () => {
        durs.querySelectorAll("button").forEach((b) => {
          b.classList.toggle("on", Number(b.dataset.min) === minutes);
        });
        const startMs = hasResume ? Number(info.resumeMs) : 0;
        const due = Number(info.dueReview || 0);
        const dueText = due ? ` 其中有 <b>${due}</b> 句到期该复习了。` : "";
        line.innerHTML = hasResume
          ? `上次学到 <b>${fmtHms(startMs)}</b>，还剩 <b>${info.pending || 0}</b> 句。${dueText}` +
            `今天 ${minutes} 分钟，大约看到 <b>${fmtHms(startMs + minutes * 60000)}</b>`
          : `这部片还没开始学，今天先看 <b>${minutes}</b> 分钟${dueText}`;
      };
      $("startWho").textContent = profile
        ? `当前学习者：${profile.name}${profile.level_label ? " · " + profile.level_label : ""}`
        : "还没选学习者";
      $("startHint").textContent = minutes <= 30
        ? "20–30 分钟一段最稳：学几句、看完就停，明天接着看。"
        : "时间越长，中间越容易走神；学完一段可以随时点「今天不看了」。";
      paint();

      durs.querySelectorAll("button").forEach((btn) => {
        btn.addEventListener("click", () => {
          minutes = Number(btn.dataset.min);
          paint();
          $("startHint").textContent = minutes <= 30
            ? "20–30 分钟一段最稳：学几句、看完就停，明天接着看。"
            : "时间越长，中间越容易走神；学完一段可以随时点「今天不看了」。";
        });
      });

      const close = (value) => {
        gate.classList.add("hidden");
        resolve(value);
      };
      $("startGo").onclick = () => {
        try { chrome.storage.local.set({ watchMinutes: minutes }); } catch (e) { /* ignore */ }
        close({ minutes });
      };
      $("startSwitch").onclick = () => close({ switch: true });
      $("startSkip").onclick = () => close({ skip: true });
      gate.classList.remove("hidden");
    });
  }

  async function fetchSummary() {
    if (!state.sessionId) return null;
    try {
      const r = await send({ type: "SUMMARY", sessionId: state.sessionId });
      return r && r.ok ? r.data : null;
    } catch (e) {
      return null;
    }
  }

  function paintSummary(sum) {
    const list = $("endList");
    const meta = $("endMeta");
    if (!sum || !(sum.items || []).length) {
      list.innerHTML = "";
      meta.textContent = "";
      return;
    }
    list.innerHTML = sum.items.map((it) => (
      `<div class="sumRow" data-say="${escapeHtml(it.english)}">
         <span class="txt">${escapeHtml(it.english)}</span>
         <span class="sc ${it.passed ? "pass" : "fail"}">${it.score}</span>
       </div>`
    )).join("");
    list.querySelectorAll(".sumRow").forEach((row) => {
      row.addEventListener("click", () => { sayEn(row.dataset.say || ""); });
    });
    const bits = [`今天学了 ${sum.learned} 句，过了 ${sum.passed} 句，平均 ${sum.avg_score} 分。`];
    if (sum.due_review) bits.push(`还有 ${sum.due_review} 句到期，下次进来会标「复习」。`);
    meta.textContent = bits.join(" ");
  }

  function openEndCard(info) {
    return new Promise((resolve) => {
      const gate = $("endGate");
      const minutes = Number(info.minutes || 0) || (info.summary && info.summary.minutes) || 0;
      const learned = info.summary ? info.summary.learned : info.learned;
      $("endHint").textContent =
        `今天看了 ${minutes} 分钟，学到 ${learned} 句。` +
        "休息一下效果更好，明天从这句往后接着看。";
      paintSummary(info.summary);
      const close = (value) => {
        gate.classList.add("hidden");
        resolve(value);
      };
      $("endMore").onclick = () => close("more");
      $("endStop").onclick = () => close("stop");
      gate.classList.remove("hidden");
    });
  }

  // 到点了：暂停并问一句，孩子不会一直看下去
  async function finishWindow() {
    const v = findVideo();
    if (v) v.pause();
    if ($("shell").classList.contains("closed")) setCollapsed(false, false);
    await sayZh("今天的份额看完了。");
    const summary = await fetchSummary();
    try {
      // 到点就先把这段时长记上：家长可能直接关标签页，不会点「今天不看了」
      await send({
        type: "WATCHED",
        sessionId: state.sessionId,
        watchedMs: (state.windowMinutes || 0) * 60_000,
      });
    } catch (e) { /* ignore */ }
    const choice = await openEndCard({
      minutes: state.windowMinutes || 0,
      learned: state.items.filter((i) => i.done).length,
      summary,
    });
    if (choice === "more") {
      const r = await send({ type: "EXTEND_WINDOW", sessionId: state.sessionId, extraMinutes: 15 });
      if (r && r.ok && r.data && r.data.window_end_ms) {
        state.window.end = r.data.window_end_ms;
        state.windowMinutes = (state.windowMinutes || 0) + 15;
        state.windowDone = false;
        renderHeader();
        await sayZh("再看十五分钟。");
        if (v) v.play().catch(() => {});
      }
      return;
    }
    state.enabled = false;
    setStatus("今天到这里，明天接着看", true);
    try {
      await send({
        type: "END_SESSION",
        sessionId: state.sessionId,
        watchedMs: (state.windowMinutes || 0) * 60_000,
      });
    } catch (e) { /* ignore */ }
  }

  // 没生成过这部片：现场调 ReAct agent（搜片 → 找字幕 → 选句），比等用户自己跑 CLI 现实。
  async function generatePlan(name) {
    if (state.generating) return;
    state.generating = true;
    think(true);
    $("title").textContent = name;
    $("sub").textContent = "正在找字幕、挑句子…第一次要 1~2 分钟";
    $("idle").classList.remove("hidden");
    $("idle").textContent = "可以先继续看电影，选好句子会弹卡片";
    const v = findVideo();
    const duration = v && Number.isFinite(v.duration) ? Math.round(v.duration) : null;
    const r = await send({ type: "GENERATE_PLAN", movie: name, everyMinutes: 2, durationSeconds: duration });
    state.generating = false;
    if (!r || !r.ok) {
      think(false);
      const why = (r && r.error) || "未知错误";
      $("sub").textContent = "没生成出来";
      $("idle").innerHTML =
        `后端说：${escapeHtml(why)}` +
        `<div class="fixRow"><button class="primary" data-generate="1">再试一次</button></div>` +
        '<div class="muted">如果提示没有中英对照，多半是字幕源只有单语；换部片或自己放一份中英 SRT 到项目 subtitles/ 目录。</div>';
      return;
    }
    const items = (r.data && r.data.item_count) || (r.data && r.data.items && r.data.items.length) || 0;
    $("sub").textContent = `计划生成好了：${items} 句`;
    init(name);     // 重新走一遍匹配 + 选人 / 时长卡片
  }

  async function ensureProfile() {
    const profiles = await fetchProfiles();
    if (profiles === null) return null;          // 后端不可用，交给后面的离线提示
    if (!profiles.length) {
      const made = await openGate([]);           // 首次使用：默认要求建一个
      if (!made) state.gateCanceled = true;
      return made || null;
    }
    const cur = await send({ type: "PROFILE_CURRENT" });
    const pid = Number(cur?.data?.profileId || 0);
    const hit = profiles.find((x) => x.id === pid);
    if (hit) return hit;
    const picked = await openGate(profiles);
    if (!picked) state.gateCanceled = true;
    return picked || null;
  }

  async function init(overrideTitle) {
    layout();
    // 先比版本：插件和后端协议对不上时，建档、选时长都没意义
    const ver = await fetchVersion();          // 后端不可用时返回 null，走后面的离线提示
    state.version = ver;
    if (ver && ver.blocked) {
      think(false);
      state.enabled = false;
      $("title").textContent = "插件该更新了";
      $("sub").textContent = `插件 ${ver.mine} < 需要的 ${ver.min}`;
      const choice = await showVersionCard(ver);
      $("idle").classList.remove("hidden");
      if (choice === "opened") {
        $("idle").innerHTML = "扩展管理页已经打开：点插件的刷新按钮，然后回到这里按 F5。" +
          '<div class="fixRow"><button class="ghost" data-reload="1">我刷新过了，重新检查</button></div>';
      } else {
        $("idle").innerHTML = "这一版先不学，只看电影。" +
          '<div class="fixRow"><button class="ghost" data-reload="1">重新检查版本</button></div>';
      }
      return;
    }
    state.activeProfile = await ensureProfile();
    const override = (overrideTitle && String(overrideTitle).trim()) || "";
    if (!state.activeProfile && state.gateCanceled) {
      // 用户选择先不选：页面别锁死，学习让位，想学时一键回来
      think(false);
      state.enabled = false;
      $("title").textContent = "跟读教练";
      $("sub").textContent = "还没选学习者，本页不学";
      $("idle").classList.remove("hidden");
      $("idle").innerHTML =
        '选一个学习者才开始记录进度：' +
        '<div class="fixRow"><button class="primary" data-setup="1">选学习者</button></div>';
      return;
    }
    $("idle").classList.remove("hidden");
    if (!override) {
      $("sub").textContent = "正在读取片名…";
      $("idle").textContent = "等画面出来再开始";
      await waitForTitle(override);
    }
    const candidates = override ? [override] : titleCandidates();
    let title = candidates[0] || "";
    host.dataset.titles = JSON.stringify(candidates);   // 排查用：看实际识别到哪些候选
    state.title = title;                                // 生成计划时默认用识别到的片名
    $("sub").textContent = "正在读取你的学习记录…";
    const slowHint = setTimeout(() => {
      $("sub").textContent = "还在匹配计划，新片要现场生成，最多约 1 分钟…";
    }, 6000);

    let planId = null;
    let lastErr = "";
    let exhausted = "";

    think(true);
    // 候选片名逐个试：og/标题常常是「爱奇艺」，清洗后还有几个候选，别被第一个卡死
    for (const cand of candidates) {
      const next = await send({ type: "NEXT_PLAN", title: cand });
      if (!next || !next.ok) {
        const why = String(next?.error || "请求失败");
        if (/Failed to fetch|NetworkError|ECONNREFUSED|ERR_|fetch failed/i.test(why)) {
          lastErr = why;
          break;                        // 后端不可用，换片名也没意义
        }
        lastErr = lastErr || why;
        continue;                       // 404：这个候选没计划，换下一个
      }
      if (next.data && next.data.plan_id) {
        planId = next.data.plan_id;
        title = cand;
        state.plan = { title: next.data.title };
        state.profile = next.data.profile;
        state.note = next.data.note || "";
        state.resumeMs = next.data.resume_ms == null ? null : Number(next.data.resume_ms);
        state.resumePending = Number(next.data.pending || 0);
        state.dueReview = Number(next.data.due_review || 0);
        const whoChip = state.activeProfile
          ? `<span class="chip">${escapeHtml(state.activeProfile.name)}</span>` : "";
        $("sub").innerHTML =
          whoChip + `<span class="chip">${state.profile.level_label}</span>` +
          `目标 ${state.profile.target_words[0]}-${state.profile.target_words[1]} 词 · ` +
          `均分 ${state.profile.avg_score}`;
        break;
      }
      if (next.data && next.data.mode === "exhausted") {
        exhausted = cand;
        break;
      }
    }

    if (exhausted) {
      think(false);
      clearTimeout(slowHint);
      $("title").textContent = exhausted;
      $("sub").textContent = "这部片的学习计划已经全部学完";
      $("idle").textContent = "换一部片，或重新生成一份新计划";
      return;
    }

    if (!planId && !lastErr) {
      // 再查一次已有计划（有些片有历史计划但不在“下一个”里）
      for (const cand of candidates) {
        const m = await send({ type: "MATCH_PLAN", title: cand });
        if (m && m.ok && m.data && m.data.matched) {
          planId = m.data.plan_id;
          title = cand;
          state.plan = { title: m.data.title };
          break;
        }
      }
    }

    if (!planId) {
      think(false);
      clearTimeout(slowHint);
      const offline = /Failed to fetch|NetworkError|ECONNREFUSED|ERR_|fetch failed/i.test(lastErr);
      $("title").textContent = title || "跟读教练";
      const reload = '<div class="fixRow"><button class="ghost" data-reload="1">刷新片名，重新识别</button></div>';
      if (offline) {
        $("sub").textContent = "连不上本地服务（后端没启动？）";
        $("idle").innerHTML =
          "先启动后端：在项目目录跑 <b>./scripts/dev.sh</b>（Windows：<b>.\\scripts\\dev.ps1</b>），" +
          "端口插件会自己发现；常驻用 <b>service.sh install</b> / <b>service.ps1 install</b>。" + reload;
      } else {
        $("sub").textContent = title ? `没匹配到「${title}」的学习计划` : "没识别出片名";
        $("idle").innerHTML =
          `识别到的片名是「${escapeHtml(title || "空")}」，可以改成正确片名重试：` +
          `<div class="fixRow"><input id="titleFix" placeholder="例如 疯狂动物城" value="">` +
          `<button class="primary" data-retry="1">重新匹配</button></div>` +
          `<div class="fixRow"><button class="primary" data-generate="1">生成学习计划</button>` +
          `<span class="muted">第一次要 1~2 分钟，会去字幕站找中英对照</span></div>` + reload;
      }
      return;
    }

    clearTimeout(slowHint);

    // 每次进片都先问一遍：谁在学 + 家长今天给多久
    think(false);
    let lastMinutes = 30;
    try {
      const st = await chrome.storage.local.get(["watchMinutes"]);
      lastMinutes = Number(st.watchMinutes) || 30;
    } catch (e) { /* ignore */ }
    const cardArgs = () => ({
      profile: state.activeProfile,
      resumeMs: state.resumeMs,
      pending: state.resumePending,
      dueReview: state.dueReview,
      minutes: lastMinutes,
    });
    let decision = (await openStartCard(cardArgs())) || {};

    // 点「切换学习者」→ 选人卡 → 选了就重载页面；点「先不选」就退回时长卡片，可以反复来回
    while (decision.switch) {
      const profiles = await fetchProfiles();
      const picked = profiles && profiles.length ? await openGate(profiles) : null;
      if (picked) {
        location.reload();
        return;
      }
      decision = (await openStartCard(cardArgs())) || {};
    }

    if (decision.skip) {
      $("sub").textContent = "今天只看电影，不学新句";
      $("idle").classList.remove("hidden");
      $("idle").textContent = "下次进来再学";
      state.enabled = false;
      return;
    }

    think(true);
    const s = await send({
      type: "START_SESSION",
      planId,
      durationMinutes: decision.minutes || null,
      startMs: state.resumeMs,
    });
    if (!s || !s.ok) {
      think(false);
      $("sub").textContent = "会话创建失败：" + (s?.error || "");
      return;
    }
    state.sessionId = s.data.session_id;
    state.items = s.data.items;
    // 有校准记录就直接套用；没有才后台录一段声音对齐（都不阻塞学习流程）
    syncAlignment(planId);
    state.windowMinutes = decision.minutes || 0;
    if (s.data.window_start_ms != null && s.data.window_end_ms != null) {
      state.window = { start: s.data.window_start_ms, end: s.data.window_end_ms };
      state.windowDone = false;
      seekToPosition(state.window.start);
    }
    if (!state.plan) state.plan = { title: s.data.title };
    think(false);
    $("idle").classList.add("hidden");          // 正常播放时只留光球，不再显示倒计时
    renderHeader();
    renderNext();

    // 每部片单独记住字幕偏移，下次进来直接用
    state.planId = planId;
    try {
      const key = `offset:${planId}`;
      const stored = await chrome.storage.local.get([key, `manual:${planId}`]);
      state.offsetMs = Number(stored[key] || 0) || 0;
      state.offsetManual = Boolean(stored[`manual:${planId}`]);
      autoCalib.samples = [];
      autoCalib.lastSeen = "";
    } catch (e) {
      state.offsetMs = 0;
    }
    $("offVal").textContent = (state.offsetMs / 1000).toFixed(1) + "s";

    try {
      const has = (prefix) => speechSynthesis.getVoices()
        .some((v) => v.lang.replace("_", "-").toLowerCase().startsWith(prefix));
      if (!has("zh")) {
        $("sub").innerHTML += '<div style="color:#ffb3b3;margin-top:4px">未检测到中文语音，中文讲解会静音（系统设置里装个 Tingting / Meijia）</div>';
      }
    } catch (e) { /* ignore */ }

    const h = await send({ type: "HISTORY", limit: 20 });
    if (h && h.ok) state.history = h.data || [];
    renderHistory();

    const t = await send({ type: "TODAY" });
    if (t && t.ok && t.data) {
      $("todayStat").textContent = `今日 ${t.data.count} 句 · 均分 ${t.data.avg_score}`;
    }
  }

  // 真实页面排查用：控制台执行 __coachDebug()
  window.__coachDebug = () => {
    const v = findVideo();
    const r = v ? v.getBoundingClientRect() : null;
    return {
      videos: document.querySelectorAll("video").length,
      video: v && {
        t: +v.currentTime.toFixed(2), paused: v.paused, ready: v.readyState,
        natural: [v.videoWidth, v.videoHeight], box: r && [Math.round(r.width), Math.round(r.height)],
      },
      enabled: state.enabled,
      items: state.items.length,
      first: state.items[0] && { id: state.items[0].id, start: state.items[0].start_ms, end: state.items[0].end_ms, done: state.items[0].done },
      activeItem: state.activeItem && state.activeItem.id,
      lastT: state.lastT && Math.round(state.lastT),
      triggered: [...state.triggered],
      sessionId: state.sessionId,
    };
  };

  // 先不显示，等视频真正出画面（拿到画面大小）再一步到位展示
  function armWhenReady() {
    const startedAt = Date.now();
    const iv = setInterval(() => {
      const v = findVideo();
      const r = v ? v.getBoundingClientRect() : null;
      // videoWidth 覆盖正常视频；纯音频/特殊播放器用 readyState 兜底
      const ready = !!(v && r && r.width > 200 &&
        (v.videoWidth > 0 || v.readyState >= 2) && (!v.paused || v.currentTime > 0));
      if (ready || Date.now() - startedAt > 8000) {
        clearInterval(iv);
        layout();
        $("shell").classList.add("armed");
      }
    }, 200);
  }
  armWhenReady();

  const waitVideo = setInterval(() => {
    if (findVideo()) {
      clearInterval(waitVideo);
      init();
    }
  }, 1000);
  setTimeout(() => clearInterval(waitVideo), 60000);
})();
