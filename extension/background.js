// 后台：统一转发 API 请求（扩展上下文不受页面 CORS 限制）
const DEFAULT_API = "http://127.0.0.1:8000";

// 正在做音频对齐的标签页，ALIGN_RESULT 回来时要转发给它
let alignTabId = 0;

async function getApiBase() {
  const { apiBase } = await chrome.storage.sync.get({ apiBase: DEFAULT_API });
  return (apiBase || DEFAULT_API).replace(/\/$/, "");
}

async function getProfileId() {
  const { profileId } = await chrome.storage.local.get({ profileId: 0 });
  return Number(profileId) || 0;
}

async function apiFetch(path, options = {}, retries = 1) {
  const base = await getApiBase();
  // 每个请求都带上当前档案，后端据此隔离计划 / 学习记录 / MA 会话
  const headers = new Headers(options.headers || {});
  const pid = await getProfileId();
  if (pid) headers.set("X-Profile-Id", String(pid));
  const init = { ...options, headers };
  let resp;
  try {
    resp = await fetch(base + path, init);
  } catch (err) {
    // MV3 的 service worker 会被回收，第一次 fetch 偶尔直接 Failed to fetch，重试一次
    if (retries > 0 && /Failed to fetch|NetworkError|ERR_/i.test(String(err))) {
      await new Promise((r) => setTimeout(r, 500));
      return apiFetch(path, options, retries - 1);
    }
    throw new Error("连不上本地服务 127.0.0.1:8000（" + String(err.message || err) + "）");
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
        // chrome:// 不能从页面链接直接跳，只能由扩展自己开标签页
        try {
          await chrome.tabs.create({ url: "chrome://extensions/" });
          return sendResponse({ ok: true, data: { opened: true } });
        } catch (err) {
          return sendResponse({ ok: false, error: String(err && err.message || err) });
        }
      }
      if (msg.type === "ALIGN_TAB") {
        // 录当前标签页的声音做字幕对齐：getMediaStreamId 只能在 SW 里拿，
        // 真正的录音在 offscreen 文档里，结果由它主动发 ALIGN_RESULT 回来
        const tabId = _sender.tab && _sender.tab.id;
        if (!tabId) return sendResponse({ ok: false, error: "没有标签页上下文，无法录音" });
        alignTabId = tabId;
        const base = await getApiBase();
        const profileId = await getProfileId();
        const streamId = await chrome.tabCapture.getMediaStreamId({ targetTabId: tabId });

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
