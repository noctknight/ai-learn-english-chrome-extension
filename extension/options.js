const DEFAULT_API = "http://127.0.0.1:8000";

const LEVEL_TEXT = {
  starter: "入门 · 3-8 词",
  beginner: "初级 · 4-9 词",
  elementary: "进阶 · 5-11 词",
  intermediate: "熟练 · 7-14 词",
};

let apiBase = DEFAULT_API;
let profiles = [];
let activeId = 0;
let editingId = 0;      // 0 表示新建

const $ = (id) => document.getElementById(id);

function say(text, ok = true) {
  const el = $("msg");
  el.textContent = text;
  el.className = ok ? "ok" : "err";
}

function api(path, options = {}) {
  const headers = new Headers(options.headers || {});
  if (activeId) headers.set("X-Profile-Id", String(activeId));
  return fetch(apiBase + path, { ...options, headers });
}

async function loadProfiles() {
  try {
    const resp = await api("/profiles");
    if (!resp.ok) throw new Error("HTTP " + resp.status);
    profiles = await resp.json();
  } catch (err) {
    $("list").innerHTML = "";
    say("读不到档案列表：先启动本地后端（" + apiBase + "）", false);
    return;
  }
  const stored = await chrome.storage.local.get({ profileId: 0 });
  activeId = Number(stored.profileId) || 0;
  render();
}

function render() {
  if (!profiles.length) {
    $("list").innerHTML = '<div class="muted">还没有档案，点下面「新建学习者」建第一个。</div>';
    return;
  }
  $("list").innerHTML = profiles.map((p) => {
    const on = p.id === activeId;
    return `<div class="card${on ? " active" : ""}">
      <div class="top">
        <b>${escapeHtml(p.name)}</b>
        <span class="tag${on ? " on" : ""}">${on ? "当前使用" : "未选中"}</span>
      </div>
      <div class="meta">${p.age ? p.age + " 岁 · " : ""}${LEVEL_TEXT[p.english_level] || p.level_label} · ${p.plan_count} 部影片计划</div>
      <div class="actions">
        ${on ? "" : `<button data-act="use" data-id="${p.id}">设为当前</button>`}
        <button class="ghost" data-act="edit" data-id="${p.id}">编辑</button>
        <button class="danger" data-act="del" data-id="${p.id}">删除</button>
      </div>
    </div>`;
  }).join("");

  $("list").querySelectorAll("button[data-act]").forEach((btn) => {
    btn.addEventListener("click", () => handle(btn.dataset.act, Number(btn.dataset.id)));
  });
}

function escapeHtml(text) {
  return String(text || "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));
}

async function handle(act, id) {
  if (act === "use") {
    activeId = id;
    await chrome.storage.local.set({ profileId: id });
    render();
    say("已切换，刷新爱奇艺页面生效");
    return;
  }
  if (act === "edit") {
    const p = profiles.find((x) => x.id === id);
    openForm(p);
    return;
  }
  if (act === "del") {
    const p = profiles.find((x) => x.id === id);
    if (!confirm(`删除「${p.name}」？这个档案的学习计划和学习记录会一起删掉。`)) return;
    const resp = await api(`/profiles/${id}`, { method: "DELETE" });
    if (!resp.ok && resp.status !== 204) { say("删除失败", false); return; }
    if (activeId === id) {
      activeId = 0;
      await chrome.storage.local.set({ profileId: 0 });
    }
    say("已删除");
    loadProfiles();
  }
}

function openForm(p) {
  editingId = p ? p.id : 0;
  $("pName").value = p ? p.name : "";
  $("pAge").value = p && p.age != null ? p.age : "";
  $("pLevel").value = p ? p.english_level : "beginner";
  $("form").classList.add("show");
  $("pName").focus();
}

function closeForm() {
  $("form").classList.remove("show");
  editingId = 0;
}

$("addBtn").addEventListener("click", () => openForm(null));
$("cancelBtn").addEventListener("click", closeForm);
$("reloadBtn").addEventListener("click", loadProfiles);

$("submitBtn").addEventListener("click", async () => {
  const name = $("pName").value.trim();
  if (!name) { say("昵称不能为空", false); return; }
  const payload = { name, english_level: $("pLevel").value };
  const age = $("pAge").value.trim();
  if (age) payload.age = Number(age);

  const resp = await api(editingId ? `/profiles/${editingId}` : "/profiles", {
    method: editingId ? "PATCH" : "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!resp.ok) {
    const detail = await resp.text();
    say("保存失败：" + detail.slice(0, 120), false);
    return;
  }
  const saved = await resp.json();
  if (!activeId) {
    activeId = saved.id;
    await chrome.storage.local.set({ profileId: saved.id });
  }
  closeForm();
  say("已保存");
  loadProfiles();
});

$("saveApi").addEventListener("click", () => {
  apiBase = ($("apiBase").value.trim() || DEFAULT_API).replace(/\/$/, "");
  chrome.storage.sync.set({ apiBase }, () => {
    say("已保存 API 地址：" + apiBase);
    loadProfiles();
  });
});

chrome.storage.sync.get({ apiBase: DEFAULT_API }, ({ apiBase: saved }) => {
  apiBase = (saved || DEFAULT_API).replace(/\/$/, "");
  $("apiBase").value = apiBase;
  loadProfiles();
});
