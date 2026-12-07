// offscreen：拿到标签页音频流，录一段后直接 POST 给后端做 ASR 对齐。
// service worker 里没有 DOM / getUserMedia / MediaRecorder，所以这些只能在这做。
let recorder = null;
let chunks = [];
let stopTimer = null;

function stopRecording() {
  if (stopTimer) {
    clearTimeout(stopTimer);
    stopTimer = null;
  }
  if (recorder && recorder.state !== "inactive") {
    recorder.stop();
  }
}

async function startAlign(payload) {
  const { streamId, planId, videoUrl, force, apiBase, profileId, seconds } = payload;
  chunks = [];

  const stream = await navigator.mediaDevices.getUserMedia({
    audio: {
      mandatory: {
        chromeMediaSource: "tab",
        chromeMediaSourceId: streamId,
      },
    },
  });

  recorder = new MediaRecorder(stream, { mimeType: "audio/webm;codecs=opus" });
  recorder.ondataavailable = (e) => {
    if (e.data && e.data.size) chunks.push(e.data);
  };

  const done = new Promise((resolve) => {
    recorder.onstop = async () => {
      stream.getTracks().forEach((t) => t.stop());
      const blob = new Blob(chunks, { type: "audio/webm" });
      const form = new FormData();
      form.append("plan_id", String(planId));
      if (videoUrl) form.append("video_url", videoUrl);
      if (force) form.append("force", "true");
      form.append("audio", blob, "tab-audio.webm");
      const headers = {};
      if (profileId) headers["X-Profile-Id"] = String(profileId);
      try {
        const resp = await fetch(apiBase + "/subtitles/align", {
          method: "POST",
          headers,
          body: form,
        });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) {
          resolve({ type: "ALIGN_RESULT", ok: false, error: data.detail || `HTTP ${resp.status}` });
        } else {
          resolve({ type: "ALIGN_RESULT", ok: true, data });
        }
      } catch (err) {
        resolve({ type: "ALIGN_RESULT", ok: false, error: String(err && err.message || err) });
      }
    };
  });

  recorder.start(1_000);
  stopTimer = setTimeout(stopRecording, Math.max(30_000, Number(seconds) || 240_000));

  const result = await done;
  chrome.runtime.sendMessage(result);
}

chrome.runtime.onMessage.addListener((msg) => {
  if (msg.type === "START_ALIGN") {
    startAlign(msg).catch((err) => {
      chrome.runtime.sendMessage({
        type: "ALIGN_RESULT",
        ok: false,
        error: String(err && err.message || err),
      });
    });
  }
  if (msg.type === "STOP_ALIGN") {
    stopRecording();
  }
});
