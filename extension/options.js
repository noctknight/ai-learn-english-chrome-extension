const DEFAULT_API = "http://127.0.0.1:8000";

chrome.storage.sync.get({ apiBase: DEFAULT_API }, ({ apiBase }) => {
  document.getElementById("apiBase").value = apiBase;
});

document.getElementById("save").addEventListener("click", () => {
  const apiBase = document.getElementById("apiBase").value.trim() || DEFAULT_API;
  chrome.storage.sync.set({ apiBase }, () => {
    const el = document.getElementById("result");
    el.textContent = "已保存：" + apiBase;
    el.style.color = "#059669";
  });
});
