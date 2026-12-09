// 留空 = 自动发现：后端端口是首次启动时随机挑的，写死 8000 会连不上
let DEFAULT_API = "";

const LEVEL_TEXT = {
  starter: "入门 · 3-8 词",
  beginner: "初级 · 4-9 词",
  elementary: "进阶 · 5-11 词",
  intermediate: "熟练 · 7-14 词",
};

let apiBase = "";
let apiManual = false;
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
  if (!apiBase) return Promise.reject(new Error("还没找到本地后端"));
  return fetch(apiBase + path, { ...options, headers });
}

function showApiMode(text, ok = true) {
  const el = $("apiMode");
  if (!el) return;
  el.textContent = text;
  el.className = ok ? "hint" : "hint err";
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
  if (profiles.length) loadReport();     // 进设置页就把当前学习者的周报摆出来，别等家长去点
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
  const typed = $("apiBase").value.trim().replace(/\/$/, "");
  apiBase = typed;
  apiManual = Boolean(typed);
  chrome.storage.sync.set({ apiBase: typed, apiBaseManual: apiManual }, () => {
    if (apiManual) {
      showApiMode("已固定使用：" + typed + "（清空输入框保存 = 回到自动发现）");
    } else {
      showApiMode("已改为自动发现，正在重新扫描…");
      detectApi();
    }
    say(apiManual ? "已保存 API 地址：" + typed : "已切换为自动发现");
    if (apiBase) loadProfiles();
  });
});

async function detectApi() {
  showApiMode("正在扫描 10000-10049…");
  try {
    const r = await chrome.runtime.sendMessage({ type: "DISCOVER_API" });
    if (r && r.ok) {
      apiBase = r.data.base;
      // 不往输入框里填：留空才代表「自动发现」，填上就等于用户手填固定了
      const port = r.data.health && r.data.health.port;
      showApiMode(`自动发现：${apiBase}` + (port ? `（配置文件里的端口 ${port}）` : "") + "，不用手填。");
      loadProfiles();
      return true;
    }
    showApiMode("没扫到后端：先在项目目录跑 ./scripts/dev.sh（Windows: .\\scripts\\dev.ps1）", false);
  } catch (err) {
    showApiMode("自动检测失败：" + String(err && err.message || err), false);
  }
  return false;
}

$("detectApi").addEventListener("click", () => detectApi());

chrome.storage.sync.get({ apiBase: "", apiBaseManual: false }, async ({ apiBase: saved, apiBaseManual }) => {
  apiManual = Boolean(apiBaseManual);
  apiBase = String(saved || "").replace(/\/$/, "");
  if (apiManual && apiBase) {
    $("apiBase").value = apiBase;
    showApiMode("固定使用：" + apiBase);
    loadProfiles();
    return;
  }
  const local = await chrome.storage.local.get({ apiBaseAuto: "" });
  if (local.apiBaseAuto) {
    apiBase = local.apiBaseAuto;
    showApiMode("上次自动发现：" + apiBase + "，正在确认…");
    loadProfiles();
  }
  detectApi();
});


// ---------- 家长周报 ----------
let lastReport = null;

function reportMarkdown(r) {
  const lines = [
    `# ${r.name} 的学习周报（${r.start_date} ~ ${r.end_date}）`,
    "",
    `- 观看时长：${r.total_minutes} 分钟 / ${r.total_sessions} 段`,
    `- 新学句子：${r.total_learned} 句（通过 ${r.total_passed} 句）`,
    `- 平均分：${r.avg_score}`,
    `- 活跃天数：${r.active_days} / ${r.days}`,
    `- 记忆库：${r.tracked_sentences} 句，平均稳定度 ${r.avg_stability} 天，当前到期 ${r.due_now} 句`,
    "",
    "## 每日明细",
    "",
    "| 日期 | 时长(分) | 学习 | 通过 | 均分 |",
    "|---|---|---|---|---|",
    ...r.daily.map((d) => `| ${d.date} | ${d.watched_minutes} | ${d.learned} | ${d.passed} | ${d.avg_score} |`),
    "",
    "## 下周复习计划（按记忆曲线到期日）",
    "",
    "| 日期 | 星期 | 复习 | 新句 | 合计 |",
    "|---|---|---|---|---|",
    ...r.next_week.map((d) => `| ${d.date} | ${d.weekday} | ${d.due} | ${d.new} | ${d.total} |`),
    "",
    r.note,
  ];
  if (r.weak_words.length) {
    lines.push("", "## 需要留意", "", r.weak_words.map((w) => `${w.word}×${w.count}`).join("、"));
  }
  return lines.join("\n");
}

function renderReport(r) {
  lastReport = r;
  const daily = r.daily.map((d) => `
    <tr><td>${d.date.slice(5)}</td><td>${d.watched_minutes}</td>
    <td>${d.learned}</td><td>${d.passed}</td><td>${d.avg_score}</td></tr>`).join("");
  const week = r.next_week.map((d) => `
    <tr class="${d.is_weekend ? "weekend" : ""}"><td>${d.date.slice(5)} 周${d.weekday}</td>
    <td>${d.due}</td><td>${d.new}</td><td><b>${d.total}</b></td></tr>`).join("");
  const weak = r.weak_words.length
    ? r.weak_words.map((w) => `<span class="tagword">${escapeHtml(w.word)} ×${w.count}</span>`).join("")
    : '<span class="muted">暂时没有反复卡住的词。</span>';

  document.getElementById("report").innerHTML = `
    <div class="stats">
      <div class="stat"><b>${r.total_minutes}</b><span>分钟</span></div>
      <div class="stat"><b>${r.total_learned}</b><span>新学句子</span></div>
      <div class="stat"><b>${r.avg_score}</b><span>平均分</span></div>
      <div class="stat"><b>${r.due_now}</b><span>到期待复习</span></div>
    </div>
    <div class="subhead">每日明细</div>
    <table><thead><tr><th>日期</th><th>时长(分)</th><th>学习</th><th>通过</th><th>均分</th></tr></thead>
      <tbody>${daily}</tbody></table>
    <div class="subhead">下周复习计划（共 ${r.next_week_due} 句复习 + ${r.next_week_new} 句新内容）</div>
    <table><thead><tr><th>日期</th><th>复习</th><th>新句</th><th>合计</th></tr></thead>
      <tbody>${week}</tbody></table>
    <div class="hint">${escapeHtml(r.note)} 复习量按 FSRS 到期日分桶，逾期统一算到第一天。</div>
    <div class="subhead">需要留意</div><div>${weak}</div>`;
}

async function loadReport() {
  const target = activeId || (profiles[0] && profiles[0].id);
  if (!target) {
    document.getElementById("report").innerHTML = '<div class="muted">先建一个学习者再看周报。</div>';
    return;
  }
  const days = Number(document.getElementById("reportDays").value) || 7;
  let resp;
  try {
    resp = await api(`/profiles/${target}/report?days=${days}`);
  } catch (err) {
    resp = null;
  }
  if (!resp || !resp.ok) {
    document.getElementById("report").innerHTML = '<div class="muted">读不到周报：先启动本地后端。</div>';
    return;
  }
  const data = await resp.json();
  const box = document.getElementById("newPerDay");
  if (box) box.value = data.new_per_day_auto ? "" : String(data.new_per_day);
  const hint = document.getElementById("newPerDayHint");
  if (hint) {
    hint.textContent = data.new_per_day_auto
      ? `当前自动算：每天 ${data.new_per_day} 句（0 或留空 = 自动）`
      : `当前家长设定：每天 ${data.new_per_day} 句（0 = 改回自动）`;
  }
  renderReport(data);
}

document.getElementById("reportBtn").addEventListener("click", () => { loadReport(); });

// 「每天新句」既是页面配置，也是周报里的配置：写进档案，下次周报直接按它排
document.getElementById("saveNewPerDay").addEventListener("click", async () => {
  const target = activeId || (profiles[0] && profiles[0].id);
  if (!target) { say("先建一个学习者", false); return; }
  const raw = document.getElementById("newPerDay").value.trim();
  const value = raw === "" ? 0 : Math.max(0, Math.min(30, Number(raw) || 0));
  try {
    const resp = await api(`/profiles/${target}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ new_per_day: value }),
    });
    if (!resp.ok) throw new Error("HTTP " + resp.status);
    say(value ? `每天新句改成 ${value} 句` : "每天新句改回自动", true);
    loadReport();
    loadProfiles();
  } catch (err) {
    say("保存失败：" + String(err.message || err), false);
  }
});

document.getElementById("copyMd").addEventListener("click", async () => {
  if (!lastReport) { say("先生成周报", false); return; }
  try {
    await navigator.clipboard.writeText(reportMarkdown(lastReport));
    say("周报已复制为 Markdown");
  } catch (err) {
    say("复制失败：" + String(err.message || err), false);
  }
});
