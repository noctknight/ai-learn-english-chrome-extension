// 后台：统一转发 API 请求（扩展上下文不受页面 CORS 限制）
//
// 后端端口不再固定 8000：首次启动会在 10000-10049 里随机挑一个空闲端口，
// 存进 ~/.ai-english-coach/config.json。插件在同段区间里扫一遍，
// 只认 /health 返回 service === "ai-english-coach" 的那个。
const PORT_BAND = [10000, 10049];
const SERVICE_ID = "ai-english-coach";

// 正在做音频对齐的标签页，ALIGN_RESULT 回来时要转发给它
let alignTabId = 0;
let apiBaseCache = "";

function extensionsPageUrl() {
  const ua = navigator.userAgent;
  if (/\bEdg\//.test(ua)) return "edge://extensions/";
  if (/\bOPR\//.test(ua)) return "opera://extensions/";
  return "chrome://extensions/";
}

async function probeApi(base, timeoutMs = 400) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeoutMs);
  try {
    const resp = await fetch(base + "/health", { signal: ctrl.signal, cache: "no-store" });
    if (!resp.ok) return null;
    const data = await resp.json();
    return data && data.service === SERVICE_ID ? data : null;
  } catch (e) {
    return null;
  } finally {
    clearTimeout(timer);
  }
}

async function discoverApi() {
  const [lo, hi] = PORT_BAND;
  const ports = [];
  for (let p = lo; p <= hi; p += 1) ports.push(p);
  const hits = await Promise.all(
    ports.map(async (p) => {
      const base = `http://127.0.0.1:${p}`;
      const health = await probeApi(base);
      return health ? { base, health } : null;
    })
  );
  const hit = hits.find(Boolean);
  return hit || null;
}

async function getApiBase({ rediscover = false } = {}) {
  const sync = await chrome.storage.sync.get({ apiBase: "", apiBaseManual: false });
  const manual = String(sync.apiBase || "").replace(/\/$/, "");
  // 用户手填的地址优先（自建服务器 / 改过端口的情况）
  if (sync.apiBaseManual && manual) return manual;

  if (!rediscover && apiBaseCache) return apiBaseCache;
  if (!rediscover) {
    const local = await chrome.storage.local.get({ apiBaseAuto: "" });
    if (local.apiBaseAuto && (await probeApi(local.apiBaseAuto))) {
      apiBaseCache = local.apiBaseAuto;
      return apiBaseCache;
    }
  }
  const hit = await discoverApi();
  if (hit) {
    apiBaseCache = hit.base;
    await chrome.storage.local.set({ apiBaseAuto: hit.base, apiPort: hit.health.port || null });
    return hit.base;
  }
  if (manual) return manual;
  apiBaseCache = "";
  return "";
}

async function getProfileId() {
  const { profileId } = await chrome.storage.local.get({ profileId: 0 });
  return Number(profileId) || 0;
}

async function apiFetch(path, options = {}, retries = 1) {
  const base = await getApiBase({ rediscover: retries === 0 && !apiBaseCache });
  if (!base) {
    throw new Error(
      "没找到本地服务：先在电脑上启动后端（./scripts/dev.sh 或 ./scripts/service.sh install），" +
        "插件会自动发现它的端口"
    );
  }
  // 每个请求都带上当前档案，后端据此隔离计划 / 学习记录 / MA 会话
  const headers = new Headers(options.headers || {});
  const pid = await getProfileId();
  if (pid) headers.set("X-Profile-Id", String(pid));
  const init = { ...options, headers };
  let resp;
  try {
    resp = await fetch(base + path, init);
  } catch (err) {
    // MV3 的 service worker 会被回收，第一次 fetch 偶尔直接 Failed to fetch；
    // 也可能是后端换了端口（配置被删 / 手动改过），所以清掉缓存重扫一次
    if (retries > 0 && /Failed to fetch|NetworkError|ERR_|aborted/i.test(String(err))) {
      apiBaseCache = "";
      await new Promise((r) => setTimeout(r, 400));
      return apiFetch(path, options, retries - 1);
    }
    throw new Error("连不上本地服务 " + base + "（" + String(err.message || err) + "）");
  }
  const text = await resp.text();
  let data;
  try { data = JSON.parse(text); } catch { data = { raw: text }; }
  if (!resp.ok) {
    throw new Error(data.detail || `HTTP ${resp.status}`);
  }
  return data;
}

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  // offscreen 录完音、后端对齐完，把结果转发给发起对齐的内容脚本，然后关掉 offscreen
  if (msg.type === "ALIGN_RESULT" && sender.url && sender.url.endsWith("/offscreen.html")) {
    if (alignTabId) {
      chrome.tabs.sendMessage(alignTabId, msg).catch(() => {});
    }
    chrome.offscreen.closeDocument().catch(() => {});
    return false;
  }
  (async () => {
    try {
      if (msg.type === "MATCH_PLAN") {
        const q = new URLSearchParams({ title: msg.title });
        return sendResponse({ ok: true, data: await apiFetch(`/plans/match?${q}`) });
      }
      if (msg.type === "GENERATE_PLAN") {
        return sendResponse({
          ok: true,
          data: await apiFetch("/plans/generate", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              movie: msg.movie,
              every_minutes: msg.everyMinutes || 2,
              count: 40,
              duration_seconds: msg.durationSeconds || null,
            }),
          }),
        });
      }
      if (msg.type === "NEXT_PLAN") {
        const q = new URLSearchParams({ title: msg.title });
        return sendResponse({ ok: true, data: await apiFetch(`/plans/next?${q}`) });
      }
      if (msg.type === "BRIEF") {
        return sendResponse({ ok: true, data: await apiFetch(`/plans/items/${msg.itemId}/brief`) });
      }
      if (msg.type === "HISTORY") {
        const q = new URLSearchParams({ limit: String(msg.limit || 20) });
        if (msg.planId) q.set("plan_id", String(msg.planId));
        return sendResponse({ ok: true, data: await apiFetch(`/learning/history?${q}`) });
      }
      if (msg.type === "TODAY") {
        return sendResponse({ ok: true, data: await apiFetch("/learning/today") });
      }
      if (msg.type === "START_SESSION") {
        // durationMinutes / startMs：家长设的今日时长 + 续播位置（后端据此算今天的时间窗）
        return sendResponse({ ok: true, data: await apiFetch(`/plans/${msg.planId}/start`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            duration_minutes: msg.durationMinutes || null,
            start_ms: msg.startMs == null ? null : Number(msg.startMs),
          }),
        }) });
      }
      if (msg.type === "SUMMARY") {
        return sendResponse({ ok: true, data: await apiFetch(`/sessions/${msg.sessionId}/summary`) });
      }
      if (msg.type === "REPORT") {
        const q = new URLSearchParams({ days: String(msg.days || 7) });
        return sendResponse({ ok: true, data: await apiFetch(`/profiles/${msg.profileId}/report?${q}`) });
      }
      if (msg.type === "EXTEND_WINDOW") {
        return sendResponse({ ok: true, data: await apiFetch(`/sessions/${msg.sessionId}/window`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ extra_minutes: msg.extraMinutes || 15 }),
        }) });
      }
      if (msg.type === "SUBMIT_ATTEMPT") {
        // 消息通道是 JSON 序列化，Blob/ArrayBuffer 无法直接传递，content 侧转成 base64
        const bin = atob(msg.audioBase64 || "");
        const bytes = new Uint8Array(bin.length);
        for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
        const form = new FormData();
        form.append("plan_item_id", String(msg.planItemId));
        form.append("study_ms", String(msg.studyMs || 0));
        if (msg.voicedRatio != null) form.append("voiced_ratio", String(msg.voicedRatio));
        form.append("audio", new Blob([bytes], { type: "audio/wav" }), "reading.wav");
        return sendResponse({ ok: true, data: await apiFetch(`/sessions/${msg.sessionId}/attempt`, { method: "POST", body: form }) });
      }
      if (msg.type === "SUBMIT_WORD") {
        const bin = atob(msg.audioBase64 || "");
        const bytes = new Uint8Array(bin.length);
        for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
        const form = new FormData();
        form.append("plan_item_id", String(msg.planItemId));
        form.append("word", msg.word);
        form.append("study_ms", String(msg.studyMs || 0));
        if (msg.voicedRatio != null) form.append("voiced_ratio", String(msg.voicedRatio));
        form.append("audio", new Blob([bytes], { type: "audio/wav" }), "word.wav");
        return sendResponse({ ok: true, data: await apiFetch(`/sessions/${msg.sessionId}/word`, { method: "POST", body: form }) });
      }
      if (msg.type === "WATCHED") {
        return sendResponse({
          ok: true,
          data: await apiFetch(`/sessions/${msg.sessionId}/watched`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ watched_ms: msg.watchedMs || 0 }),
          }),
        });
      }
      if (msg.type === "END_SESSION") {
        return sendResponse({
          ok: true,
          data: await apiFetch(`/sessions/${msg.sessionId}/end`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ watched_ms: msg.watchedMs || 0 }),
          }),
        });
      }
      if (msg.type === "PROFILE_LIST") {
        return sendResponse({ ok: true, data: await apiFetch("/profiles") });
      }
      if (msg.type === "PROFILE_CREATE") {
        return sendResponse({
          ok: true,
          data: await apiFetch("/profiles", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(msg.profile || {}),
          }),
        });
      }
      if (msg.type === "PROFILE_UPDATE") {
        return sendResponse({
          ok: true,
          data: await apiFetch(`/profiles/${msg.profileId}`, {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(msg.profile || {}),
          }),
        });
      }
      if (msg.type === "PROFILE_DELETE") {
        return sendResponse({
          ok: true,
          data: await apiFetch(`/profiles/${msg.profileId}`, { method: "DELETE" }),
        });
      }
      if (msg.type === "PROFILE_PROGRESS") {
        return sendResponse({ ok: true, data: await apiFetch(`/profiles/${msg.profileId}/progress`) });
      }
      if (msg.type === "PROFILE_SELECT") {
        await chrome.storage.local.set({ profileId: Number(msg.profileId) || 0 });
        return sendResponse({ ok: true, data: { profileId: Number(msg.profileId) || 0 } });
      }
      if (msg.type === "PROFILE_CURRENT") {
        return sendResponse({ ok: true, data: { profileId: await getProfileId() } });
      }
      if (msg.type === "OPEN_OPTIONS") {
        chrome.runtime.openOptionsPage();
        return sendResponse({ ok: true });
      }
      if (msg.type === "VERSION") {
        return sendResponse({ ok: true, data: await apiFetch("/version") });
      }
      if (msg.type === "OPEN_EXTENSIONS") {
        // chrome:// 不能从页面链接直接跳，只能由扩展自己开标签页；
        // Edge 的内置页是 edge://extensions，Opera 是 opera://extensions
        const url = extensionsPageUrl();
        try {
          await chrome.tabs.create({ url });
          return sendResponse({ ok: true, data: { opened: true, url } });
        } catch (err) {
          return sendResponse({ ok: false, error: String(err && err.message || err), url });
        }
      }
      if (msg.type === "DISCOVER_API") {
        const hit = await discoverApi();
        if (!hit) {
          return sendResponse({ ok: false, error: `没扫到 ${SERVICE_ID}（${PORT_BAND[0]}-${PORT_BAND[1]}）` });
        }
        apiBaseCache = hit.base;
        await chrome.storage.local.set({ apiBaseAuto: hit.base, apiPort: hit.health.port || null });
        return sendResponse({ ok: true, data: { base: hit.base, health: hit.health } });
      }
      if (msg.type === "ALIGN_TAB") {
        // 录当前标签页的声音做字幕对齐：getMediaStreamId 只能在 SW 里拿，
        // 真正的录音在 offscreen 文档里，结果由它主动发 ALIGN_RESULT 回来
        const tabId = _sender.tab && _sender.tab.id;
        if (!tabId) return sendResponse({ ok: false, error: "没有标签页上下文，无法录音" });
        if (!chrome.tabCapture || !chrome.tabCapture.getMediaStreamId || !chrome.offscreen) {
          return sendResponse({
            ok: false,
            error: "当前浏览器不支持标签页录音，跳过字幕校准（不影响正常学习）",
          });
        }
        alignTabId = tabId;
        const base = await getApiBase();
        if (!base) return sendResponse({ ok: false, error: "没找到本地服务，先启动后端" });
        const profileId = await getProfileId();
        let streamId;
        try {
          streamId = await chrome.tabCapture.getMediaStreamId({ targetTabId: tabId });
        } catch (err) {
          return sendResponse({ ok: false, error: "拿不到标签页音频流：" + String(err && err.message || err) });
        }

        if (!(await chrome.offscreen.hasDocument())) {
          await chrome.offscreen.createDocument({
            url: "offscreen.html",
            reasons: ["USER_MEDIA"],
            justification: "录制当前标签页音频，用于把字幕时间轴对齐到画面",
          });
        }
        await chrome.runtime.sendMessage({
          type: "START_ALIGN",
          streamId,
          planId: msg.planId,
          videoUrl: msg.videoUrl || "",
          force: Boolean(msg.force),
          apiBase: base,
          profileId,
          seconds: msg.seconds || 240,
        });
        return sendResponse({ ok: true, data: { started: true } });
      }
      if (msg.type === "GET_ALIGNMENT") {
        // 这一集量过没有？命中就把上次的偏移直接套用，不再录音跑 ASR
        const q = new URLSearchParams({ plan_id: String(msg.planId) });
        if (msg.videoUrl) q.set("video_url", msg.videoUrl);
        if (msg.model) q.set("model", msg.model);
        return sendResponse({ ok: true, data: await apiFetch(`/subtitles/alignment?${q}`) });
      }
      if (msg.type === "APPLY_ALIGNMENT") {
        // 记录在库里、但当前计划的时间轴可能还是原始的：让后端重写一遍 SRT 和 items
        const form = new FormData();
        form.append("plan_id", String(msg.planId));
        if (msg.videoUrl) form.append("video_url", msg.videoUrl);
        if (msg.model) form.append("model", msg.model);
        return sendResponse({ ok: true, data: await apiFetch("/subtitles/alignment/apply", {
          method: "POST",
          body: form,
        }) });
      }
      if (msg.type === "RESET_ALIGNMENT") {
        const form = new FormData();
        form.append("plan_id", String(msg.planId));
        if (msg.videoUrl) form.append("video_url", msg.videoUrl);
        form.append("all_models", "true");
        return sendResponse({ ok: true, data: await apiFetch("/subtitles/alignment/reset", {
          method: "POST",
          body: form,
        }) });
      }
      if (msg.type === "HEALTH") {
        return sendResponse({ ok: true, data: await apiFetch("/health") });
      }
      sendResponse({ ok: false, error: "unknown message" });
    } catch (err) {
      sendResponse({ ok: false, error: String(err.message || err) });
    }
  })();
  return true; // 异步响应
});
