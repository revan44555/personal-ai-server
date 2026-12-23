import { createChatAPI } from "./api.js";
import { consumeSSEStream } from "./sse-module.js";

"use strict";
const $ = id => document.getElementById(id);
const store = {
  get(area, key) { try { return JSON.parse(window[area].getItem(key)); } catch { return null; } },
  set(area, key, value) { try { window[area].setItem(key, JSON.stringify(value)); } catch {} },
  del(area, key) { try { window[area].removeItem(key); } catch {} }
};
const settings = Object.assign({system: "", temp: 0.7, max: 1024, stream: !/\.(trycloudflare\.com|workers\.dev)$/.test(location.hostname), tools: false, rag: false},
                               store.get("localStorage", "pa_settings") || {});
store.del("localStorage", "pa_key");
store.del("sessionStorage", "pa_key");
let apiKey = "";
let chats = store.get("localStorage", "pa_chats") || [];
let current = chats[0] || newChat();
let controller = null;
let pending = [];   // files waiting to be sent
/* For a 16384-token context; leaves room for the question and the answer. */
const FILE_LIMIT = 32000;
const ROLES = {
  general: ["Ümumi", ""],
  translator: ["Tərcüməçi", "Sən tərcüməçisən. Verilən mətni tərcümə et: Azərbaycan dilindədirsə ingiliscəyə, başqa dildədirsə Azərbaycan dilinə. İstifadəçi dil göstərərsə, ona əməl et. Yalnız tərcüməni yaz."],
  coder: ["Kod köməkçisi", "Sən təcrübəli proqramçısan. Əvvəlcə problemi qısa izah et, sonra işlək kodu kod blokunda ver. Əmin olmadığın yeri açıq de."],
  summary: ["Xülasəçi", "Verilən mətnin əsas fikirlərini qısa maddələrlə yaz. Mətndə olmayan heç nə əlavə etmə."]
};
let model = "local";

const TOOL_DEFINITIONS = [
  {type: "function", function: {
    name: "get_weather",
    description: "Get current weather for a city.",
    parameters: {type: "object", properties: {city: {type: "string", minLength: 2, maxLength: 100}},
      required: ["city"], additionalProperties: false}
  }},
  {type: "function", function: {
    name: "calculate",
    description: "Calculate a basic arithmetic expression.",
    parameters: {type: "object", properties: {expression: {type: "string", minLength: 1, maxLength: 256}},
      required: ["expression"], additionalProperties: false}
  }}
];

function newChat() {
  const chat = {id: Date.now().toString(36) + Math.random().toString(36).slice(2, 6), title: "Yeni söhbət", messages: []};
  chats.unshift(chat);
  return chat;
}
function save() {
  store.set("localStorage", "pa_chats", chats.filter(c => c.messages.length).slice(0, 50));
  renderRecentChats();
}
function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
}
function button(text, onClick) {
  const b = el("button", "", text);
  b.type = "button";
  b.addEventListener("click", onClick);
  return b;
}
async function copy(text, b) {
  const original = b.textContent;
  try {
    if (!navigator.clipboard?.writeText) throw new Error("Clipboard API bu brauzerdə əlçatan deyil.");
    await navigator.clipboard.writeText(text);
    b.textContent = "Kopyalandı";
    setTimeout(() => { if (b.isConnected) b.textContent = original; }, 1400);
  } catch (error) {
    warn("Kopyalama alınmadı: " + (error.message || "icazə verilmədi"));
  }
}

/* Model output is untrusted: it only ever reaches the page through textContent. */
function appendInline(parent, text) {
  const pattern = /(\*\*[^*]+\*\*|\*[^*\n]+\*|\x60[^\x60\n]+\x60|\[[^\]]+\]\(https?:\/\/[^\s)]+\))/g;
  let cursor = 0;
  for (const match of text.matchAll(pattern)) {
    if (match.index > cursor) parent.append(document.createTextNode(text.slice(cursor, match.index)));
    const token = match[0];
    if (token.startsWith("**")) parent.append(el("strong", "", token.slice(2, -2)));
    else if (token.startsWith("*")) parent.append(el("em", "", token.slice(1, -1)));
    else if (token.startsWith("`")) parent.append(el("code", "", token.slice(1, -1)));
    else {
      const split = token.match(/^\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)$/);
      if (split) {
        try {
          const url = new URL(split[2]);
          if (url.protocol === "https:" || url.protocol === "http:") {
            const link = el("a", "", split[1]);
            link.href = url.href;
            link.target = "_blank";
            link.rel = "noopener noreferrer";
            parent.append(link);
          } else parent.append(document.createTextNode(token));
        } catch { parent.append(document.createTextNode(token)); }
      }
    }
    cursor = match.index + token.length;
  }
  if (cursor < text.length) parent.append(document.createTextNode(text.slice(cursor)));
}
function renderText(target, text) {
  target.replaceChildren();
  const lines = String(text || "").replace(/\r\n?/g, "\n").split("\n");
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) { i++; continue; }
    if (line.startsWith("```")) {
      const language = line.slice(3).trim();
      const codeLines = [];
      i++;
      while (i < lines.length && !lines[i].startsWith("```")) codeLines.push(lines[i++]);
      if (i < lines.length) i++;
      const code = codeLines.join("\n");
      const pre = el("pre");
      const codeNode = el("code", language ? "language-" + language.replace(/[^\w+-]/g, "") : "", code);
      pre.append(codeNode);
      const copyButton = button("Kodu kopyala", () => copy(code, copyButton));
      target.append(pre, copyButton);
      continue;
    }
    const heading = line.match(/^(#{1,6})\s+(.+)$/);
    if (heading) {
      const h = el("h" + heading[1].length);
      appendInline(h, heading[2]);
      target.append(h);
      i++;
      continue;
    }
    if (i + 1 < lines.length && line.includes("|") && /^\s*\|?\s*:?-{3,}/.test(lines[i + 1])) {
      const table = el("table");
      const headerCells = line.split("|").map(cell => cell.trim()).filter((cell, index, all) => !(index === 0 && !cell) && !(index === all.length - 1 && !cell));
      const thead = el("thead"), headRow = el("tr");
      headerCells.forEach(cell => { const th = el("th"); appendInline(th, cell); headRow.append(th); });
      thead.append(headRow); table.append(thead);
      i += 2;
      const tbody = el("tbody");
      while (i < lines.length && lines[i].includes("|") && lines[i].trim()) {
        const cells = lines[i].split("|").map(cell => cell.trim()).filter((cell, index, all) => !(index === 0 && !cell) && !(index === all.length - 1 && !cell));
        const row = el("tr");
        cells.forEach(cell => { const td = el("td"); appendInline(td, cell); row.append(td); });
        tbody.append(row); i++;
      }
      table.append(tbody); target.append(table);
      continue;
    }
    if (/^\s*>/.test(line)) {
      const quote = el("blockquote");
      while (i < lines.length && /^\s*>/.test(lines[i])) {
        const p = el("p");
        appendInline(p, lines[i++].replace(/^\s*>\s?/, ""));
        quote.append(p);
      }
      target.append(quote);
      continue;
    }
    if (/^\s*[-*+]\s+/.test(line) || /^\s*\d+[.)]\s+/.test(line)) {
      const ordered = /^\s*\d+[.)]\s+/.test(line);
      const list = el(ordered ? "ol" : "ul");
      const matcher = ordered ? /^\s*\d+[.)]\s+/ : /^\s*[-*+]\s+/;
      while (i < lines.length && matcher.test(lines[i])) {
        const item = el("li");
        appendInline(item, lines[i++].replace(matcher, ""));
        list.append(item);
      }
      target.append(list);
      continue;
    }
    const paragraph = [];
    while (i < lines.length && lines[i].trim() &&
      !/^\x60\x60\x60/.test(lines[i]) &&
      !/^#{1,6}\s+/.test(lines[i]) &&
      !/^\s*>/.test(lines[i]) &&
      !/^\s*[-*+]\s+/.test(lines[i]) &&
      !/^\s*\d+[.)]\s+/.test(lines[i])) {
      paragraph.push(lines[i++].trim());
    }
    const p = el("p");
    appendInline(p, paragraph.join(" "));
    target.append(p);
  }
}
/* What the model sees: the question followed by each file between clear markers. */
function content(m) {
  const files = (m.files || []).map(f => `--- Fayl: ${f.name} ---\n${f.text}\n--- ${f.name} sonu ---`);
  return [m.content, ...files].filter(Boolean).join("\n\n");
}
function renderRoles() {
  const bar = $("roles");
  bar.textContent = "";
  Object.entries(ROLES).forEach(([id, [name]]) => {
    const b = button(name, () => { current.role = id; save(); renderRoles(); });
    b.setAttribute("aria-pressed", String((current.role || "general") === id));
    bar.append(b);
  });
}
function renderAttached() {
  const bar = $("attached");
  bar.textContent = "";
  pending.forEach((f, i) => {
    const b = button(f.name + " ✕", () => { pending.splice(i, 1); renderAttached(); });
    b.setAttribute("aria-label", f.name + " faylını çıxar");
    bar.append(b);
  });
}
function warn(text) { $("state").textContent = text; $("dot").className = "bad"; }
async function addFiles(list) {
  const outcomes = [];
  for (const file of list) {
    try {
      const size = pending.reduce((n, item) => n + item.text.length, 0);
      if (file.size > FILE_LIMIT * 4) throw new Error("fayl ölçüsü limitini keçir");
      const text = await file.text();
      if (/[\u0000\uFFFD]/.test(text)) throw new Error("mətn faylı kimi oxunmadı");
      if (size + text.length > FILE_LIMIT) throw new Error("ümumi " + FILE_LIMIT + " simvol limitini keçir");
      pending.push({name: file.name.slice(0, 80), text});
      outcomes.push(file.name + ": əlavə edildi");
    } catch (error) {
      outcomes.push(file.name + ": " + (error.message || "oxuma xətası"));
    }
  }
  renderAttached();
  if (outcomes.length) {
    const rejected = outcomes.filter(item => !item.endsWith(": əlavə edildi"));
    if (rejected.length) warn(rejected.join(" · "));
    else { $("dot").className = "ok"; $("state").textContent = outcomes.join(" · "); }
  }
}

function render() {
  const log = $("log");
  log.textContent = "";
  renderRoles();
  if (!current.messages.length) {
    const welcome = el("section", "welcome");
    welcome.append(el("div", "welcome-kicker", "PERSONAL AI · LOCAL WORKSPACE"),
      el("h1", "", "Söhbətə başlayın"),
      el("p", "welcome-copy", "Yerli AI serverinizə sual verin, fayl əlavə edin və ya hazır iş axınlarından birini seçin."));
    const suggestions = el("div", "suggestions");
    [
      ["İzah et", "RAG nədir və necə işləyir?"],
      ["Kod köməkçisi", "Python-da sadə REST API nümunəsi yaz."],
      ["Xülasə", "Bu layihənin əsas imkanlarını qısa xülasə et."],
      ["Plan qur", "Şəxsi AI serverimi daha etibarlı etmək üçün addım-addım plan hazırla."]
    ].forEach(([label, prompt]) => {
      const item = button("", () => { $("input").value = prompt; grow(); send(); });
      item.className = "suggestion";
      item.append(el("strong", "", label), el("span", "", prompt));
      suggestions.append(item);
    });
    welcome.append(suggestions);
    log.append(welcome);
  }
  renderRecentChats();
  current.messages.forEach((m, i) => {
    const box = el("div", "msg " + m.role);
    const body = el("div", "body");
    if (m.role === "user") {
      (m.files || []).forEach(f => body.append(el("span", "chip", f.name)));
      if (m.files?.length && m.content) body.append(el("br"));
      body.append(m.content);
    } else renderText(body, m.content);
    box.append(body);
    if (m.role === "assistant" && !(controller && i === current.messages.length - 1)) {
      const meta = el("div", "meta");
      if (m.note) meta.append(el("span", m.failed ? "error" : "", m.note));
      const c = button("Kopyala", () => copy(m.content, c));
      if (m.content) meta.append(c);
      if (i === current.messages.length - 1) meta.append(button("Yenidən", retry));
      box.append(meta);
    }
    log.append(box);
  });
}
function toBottom(force) {
  const s = $("scroll");
  if (force || s.scrollHeight - s.scrollTop - s.clientHeight < 120) s.scrollTop = s.scrollHeight;
}
function headers() {
  const h = {"Content-Type": "application/json", "ngrok-skip-browser-warning": "1"};
  if (apiKey) h.Authorization = "Bearer " + apiKey;
  return h;
}

const api = createChatAPI({
  getSettings: () => settings,
  getModel: () => model,
  headers,
  content,
  roles: ROLES,
  toolDefinitions: TOOL_DEFINITIONS,
  consumeSSEStream
});

async function checkState() {
  const show = (cls, text) => { $("dot").className = cls; $("state").textContent = text; };
  try {
    const health = await fetch("/health", {headers: headers()});
    if (!health.ok) return show("", "Model yüklənir…");
    const res = await fetch("/v1/models", {headers: headers()});
    if (res.status === 401) return show("bad", "API açarı lazımdır (Ayarlar)");
    if (!res.ok) return show("bad", "Server xətası " + res.status);
    model = (await res.json()).data?.[0]?.id || model;
    $("model-label").textContent = model;
    show("ok", model);
  } catch { show("bad", "Serverlə əlaqə yoxdur"); }
}

async function refreshRagDocuments() {
  const response = await fetch("/rag/documents", {headers: headers()});
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(payload.error || "Sənədlər siyahısı yüklənmədi.");
  const list = $("rag-documents");
  list.textContent = "";
  const documents = payload.documents || [];
  if (!documents.length) list.append(el("li", "", "Bilik bazası boşdur."));
  for (const doc of documents) {
    const item = el("li");
    item.append(el("span", "", doc.name + " · " + doc.chunks + " hissə "));
    const remove = button("Sil", async () => {
      remove.disabled = true;
      $("rag-status").textContent = doc.name + " silinir…";
      try {
        const deleted = await fetch("/rag/documents/" + encodeURIComponent(doc.id), {
          method: "DELETE", headers: headers()
        });
        const error = await deleted.json().catch(() => ({}));
        if (!deleted.ok) throw new Error(error.error || "Sənəd silinmədi (" + deleted.status + ").");
        $("rag-status").textContent = doc.name + " silindi.";
        await refreshRagDocuments();
      } catch (error) {
        $("rag-status").textContent = error.message || "Sənəd silinərkən bağlantı xətası.";
        remove.disabled = false;
      }
    });
    item.append(remove);
    list.append(item);
  }
}

function monitoringCard(label, value, detail = "", percent = null) {
  const card = el("section", "monitor-card");
  card.append(el("div", "monitor-label", label));
  card.append(el("strong", "monitor-value", value));
  if (detail) card.append(el("small", "monitor-detail", detail));
  if (Number.isFinite(percent)) {
    const progress = el("progress", "monitor-progress");
    progress.max = 100;
    progress.value = Math.max(0, Math.min(100, percent));
    progress.setAttribute("aria-label", label + " istifadəsi");
    card.append(progress);
  }
  return card;
}
async function refreshMonitoring() {
  const output = $("monitor-output");
  output.textContent = "Monitorinq məlumatı yüklənir…";
  try {
    const response = await fetch("/monitoring", {headers: headers()});
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.error || "Monitorinq sorğusu uğursuz oldu.");
    output.replaceChildren();
    let count = 0;
    const add = (...args) => { output.append(monitoringCard(...args)); count++; };
    if (payload.gpus?.available && Array.isArray(payload.gpus.devices)) {
      for (const gpu of payload.gpus.devices) {
        const used = gpu.memory_used_mib, total = gpu.memory_total_mib;
        const vramPct = Number.isFinite(used) && Number.isFinite(total) && total > 0 ? used / total * 100 : null;
        add("GPU " + gpu.index + " · " + gpu.name, Number.isFinite(gpu.utilization_gpu_percent) ? gpu.utilization_gpu_percent + "%" : "n/a",
          "GPU yüklənməsi", gpu.utilization_gpu_percent);
        add("VRAM", Number.isFinite(vramPct) ? vramPct.toFixed(1) + "%" : "n/a",
          Number.isFinite(used) && Number.isFinite(total) ? used + " / " + total + " MiB" : "Yaddaş məlumatı yoxdur", vramPct);
        add("Temperatur", Number.isFinite(gpu.temperature_celsius) ? gpu.temperature_celsius + " °C" : "n/a", gpu.name);
      }
    } else {
      add("GPU", "Məlumat yoxdur", payload.gpus?.error || "GPU göstəriciləri əlçatan deyil.");
    }
    const metrics = payload.llama || {};
    const metricValue = key => Number.isFinite(metrics[key]) ? metrics[key] : null;
    const promptRate = metricValue("llamacpp:prompt_tokens_seconds");
    const generationRate = metricValue("llamacpp:predicted_tokens_seconds");
    const processing = metricValue("llamacpp:requests_processing");
    const deferred = metricValue("llamacpp:requests_deferred");
    const kv = metricValue("llamacpp:kv_cache_usage_ratio");
    add("Prompt sürəti", promptRate == null ? "n/a" : promptRate.toFixed(1) + " token/s");
    add("Generation sürəti", generationRate == null ? "n/a" : generationRate.toFixed(1) + " token/s");
    add("Aktiv sorğular", processing == null ? "n/a" : String(processing));
    add("Gözləyən sorğular", deferred == null ? "n/a" : String(deferred));
    if (kv != null) add("KV cache", (kv * 100).toFixed(1) + "%", "", kv * 100);
    const system = payload.system || {};
    if (Number.isFinite(system.ram_total_mib) && system.ram_total_mib > 0) {
      const ramPct = system.ram_used_mib / system.ram_total_mib * 100;
      add("RAM istifadəsi", ramPct.toFixed(1) + "%",
        system.ram_used_mib + " / " + system.ram_total_mib + " MiB", ramPct);
    }
    if (Number.isFinite(system.disk_free_gib)) add("Boş disk", system.disk_free_gib + " GiB");
    if (!payload.metrics_available) add("llama.cpp", "Metrics əlçatan deyil", "llama-server /metrics endpoint-i cavab vermədi.");
    if (!count) output.append(el("p", "monitor-empty", "Monitorinq məlumatı mövcud deyil."));
    output.append(el("p", "monitor-updated", "Son yenilənmə: " + new Date(payload.timestamp).toLocaleString()));
  } catch (error) {
    output.replaceChildren(el("p", "monitor-error", error.message || "Monitorinq xətası."));
  }
}

async function refreshSkills() {
  const list = $("skill-list");
  list.textContent = "";
  const response = await fetch("/skills", {headers: headers()});
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(payload.error || "Skills siyahısı yüklənmədi.");
  const skills = payload.skills || [];
  if (!skills.length) {
    list.append(el("li", "", "Hələ Skill quraşdırılmayıb. GitHub-dan əlavə edin."));
    return;
  }
  for (const skill of skills) {
    const item = el("li", "skill-item");
    const details = el("div", "skill-details");
    details.append(el("strong", "", skill.name));
    details.append(el("p", "", skill.description));
    const meta = [skill.license, skill.instruction_chars + " simvol"].filter(Boolean).join(" · ");
    if (meta) details.append(el("small", "", meta));
    const controls = el("div", "skill-controls");
    const toggleLabel = el("label", "check", "Aktiv");
    const toggle = el("input");
    toggle.type = "checkbox";
    toggle.checked = skill.enabled;
    toggle.addEventListener("change", async () => {
      toggle.disabled = true;
      try {
        const result = await fetch("/skills/" + encodeURIComponent(skill.name), {
          method: "PATCH", headers: headers(),
          body: JSON.stringify({enabled: toggle.checked})
        });
        const data = await result.json().catch(() => ({}));
        if (!result.ok) throw new Error(data.error || "Skill statusu dəyişmədi.");
        $("skill-status").textContent = skill.name + (toggle.checked ? " aktivdir." : " deaktiv edildi.");
      } catch (error) {
        toggle.checked = !toggle.checked;
        $("skill-status").textContent = error.message;
      } finally { toggle.disabled = false; }
    });
    toggleLabel.prepend(toggle);
    const removeSkill = button("Sil", async () => {
      if (!confirm(skill.name + " Skill silinsin?")) return;
      removeSkill.disabled = true;
      $("skill-status").textContent = skill.name + " silinir…";
      try {
        const result = await fetch("/skills/" + encodeURIComponent(skill.name), {
          method: "DELETE", headers: headers()
        });
        const data = await result.json().catch(() => ({}));
        if (!result.ok) throw new Error(data.error || "Skill silinmədi (" + result.status + ").");
        $("skill-status").textContent = skill.name + " silindi.";
        await refreshSkills();
      } catch (error) {
        $("skill-status").textContent = error.message || "Skill silinərkən bağlantı xətası.";
        removeSkill.disabled = false;
      }
    });
    controls.append(toggleLabel, removeSkill);
    item.append(details, controls);
    list.append(item);
  }
}

async function importSkill() {
  const repo = $("skill-repo").value.trim();
  const path = $("skill-path").value.trim();
  const ref = $("skill-ref").value.trim() || "main";
  if (!repo || !path) {
    $("skill-status").textContent = "GitHub repository və skill qovluğunun yolunu daxil et.";
    return;
  }
  const buttonNode = $("skill-import");
  buttonNode.disabled = true;
  buttonNode.textContent = "Yüklənir…";
  $("skill-status").textContent = "GitHub Skill yoxlanılır və import edilir.";
  try {
    const response = await fetch("/skills/import", {
      method: "POST", headers: headers(),
      body: JSON.stringify({repo, path, ref})
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.error || "Skill import edilə bilmədi.");
    $("skill-status").textContent = payload.name + " quraşdırıldı (" + payload.files + " fayl).";
    await refreshSkills();
  } catch (error) {
    $("skill-status").textContent = error.message;
  } finally {
    buttonNode.disabled = false;
    buttonNode.textContent = "GitHub-dan quraşdır";
  }
}


async function installRecommendedSkills() {
  const node = $("skill-install-all");
  node.disabled = true;
  $("skill-status").textContent = "Tövsiyə olunan 7 skill GitHub-dan yoxlanılır və quraşdırılır…";
  try {
    const response = await fetch("/skills/install-recommended", {
      method: "POST", headers: headers(), body: JSON.stringify({repo: "anthropics/skills", ref: "main"})
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.error || "Avtomatik quraşdırma uğursuz oldu.");
    $("skill-status").textContent = payload.installed.length + " quraşdırıldı, " +
      payload.skipped.length + " artıq var, " + payload.failed.length + " xəta.";
    if (payload.failed.length) $("skill-status").textContent += " " +
      payload.failed.map(item => item.name + ": " + item.error).join("; ");
    await refreshSkills();
  } catch (error) { $("skill-status").textContent = error.message; }
  finally { node.disabled = false; }
}

async function exportSkillsZip() {
  const node = $("skill-export");
  node.disabled = true;
  try {
    const response = await fetch("/skills/export.zip", {headers: headers()});
    if (!response.ok) {
      const payload = await response.json().catch(() => ({}));
      throw new Error(payload.error || "ZIP ixracı uğursuz oldu.");
    }
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement("a");
    link.href = url; link.download = "agent-skills.zip"; link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1500);
    $("skill-status").textContent = "Skill-lər ZIP arxivinə yığıldı.";
  } catch (error) { $("skill-status").textContent = error.message; }
  finally { node.disabled = false; }
}

async function importSkillsZip() {
  const file = $("skill-zip").files[0];
  if (!file) return;
  if (file.size > 2 * 1024 * 1024) {
    $("skill-status").textContent = "ZIP faylı 2 MiB limitini keçir.";
    $("skill-zip").value = ""; return;
  }
  const node = $("skill-zip");
  node.disabled = true;
  $("skill-status").textContent = "ZIP yoxlanılır və import edilir…";
  try {
    const response = await fetch("/skills/import-zip", {method: "POST", headers: headers(), body: file});
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.error || "ZIP import edilə bilmədi.");
    $("skill-status").textContent = payload.count + " skill ZIP-dən import edildi: " + payload.imported.join(", ");
    await refreshSkills();
  } catch (error) { $("skill-status").textContent = error.message; }
  finally { node.disabled = false; node.value = ""; }
}

function bytesToBase64(buffer) {
  const bytes = new Uint8Array(buffer);
  let binary = "";
  const step = 0x8000;
  for (let offset = 0; offset < bytes.length; offset += step) {
    binary += String.fromCharCode(...bytes.subarray(offset, offset + step));
  }
  return btoa(binary);
}

async function indexRagFiles() {
  const files = [...$("rag-files").files];
  if (!files.length) {
    $("rag-status").textContent = "Əvvəlcə dəstəklənən sənəd seç (.txt, .md, .csv, .pdf, .docx, .xlsx, .zip).";
    return;
  }
  $("rag-add").disabled = true;
  const outcomes = [];
  let succeeded = 0;
  try {
    for (const file of files) {
      try {
        const isZip = file.name.toLowerCase().endsWith(".zip");
        const sizeLimit = isZip ? 1_000_000 : 250_000;
        if (file.size > sizeLimit) throw new Error((isZip ? "1 MB" : "250 KB") + " limitini keçir.");
        const content_base64 = bytesToBase64(await file.arrayBuffer());
        const response = await fetch("/rag/documents", {
          method: "POST", headers: headers(),
          body: JSON.stringify({name: file.name, content_base64})
        });
        const payload = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(payload.error || "HTTP " + response.status);
        succeeded++;
        outcomes.push("✓ " + file.name + " (" + (payload.indexed ? payload.indexed + " sənəd" : payload.chunks + " hissə") + ")");
      } catch (error) {
        outcomes.push("✕ " + file.name + ": " + (error.message || "indeksləmə xətası"));
      }
    }
    $("rag-status").textContent = succeeded + "/" + files.length + " fayl indeksləndi. " + outcomes.join(" · ");
    $("rag-files").value = "";
    await refreshRagDocuments();
  } catch (error) {
    $("rag-status").textContent += " · Siyahı yenilənmədi: " + (error.message || "şəbəkə xətası");
  } finally {
    $("rag-add").disabled = false;
  }
}

async function generate() {
  const chat = current;
  const history = chat.messages.filter(m => !m.failed);
  const reply = {role: "assistant", content: ""};
  chat.messages.push(reply);
  controller = new AbortController();
  $("send").textContent = "Dayandır";
  render(); toBottom(true);
  const body = $("log").lastElementChild.querySelector(".body");
  body.textContent = "…";
  const started = performance.now();
  let start = 0;
  try {
    for (;;) {
      try {
        const apiHistory = history.slice(start).map(m => ({role: m.role, content: content(m)}));
        const rag = start === 0 ? await api.retrieveRagContext(history, controller.signal) : {context: "", count: 0};
        const skills = start === 0 ? await api.retrieveSkillContext(history, controller.signal) : [];
        let finish = null;
        let toolRounds = 0;
        let toolCount = 0;
        for (;;) {
          const result = await api.ask(apiHistory, chat.role, text => {
            reply.content += text;
            if (chat === current) { renderText(body, reply.content); toBottom(); }
          }, controller.signal, rag.context, skills);
          finish = result.finish;
          const calls = result.toolCalls || [];
          if (!calls.length) break;
          if (!settings.tools) throw new Error("Tool çağırışı alındı, amma təhlükəsiz alətlər ayarlarda bağlıdır.");
          if (toolRounds >= 3) throw new Error("Alət çağırışlarının maksimum dövr sayı keçildi.");
          apiHistory.push({role: "assistant", content: null, tool_calls: calls});
          for (const call of calls) {
            let toolResult;
            if (toolCount >= 3) {
              toolResult = {error: "Bu cavab üçün alət limiti (3) keçildi."};
            } else {
              toolCount++;
              try { toolResult = await api.executeToolCall(call, controller.signal); }
              catch (error) { toolResult = {error: error.message || "Tool execution failed"}; }
            }
            apiHistory.push({
              role: "tool", tool_call_id: call.id,
              content: JSON.stringify(toolResult)
            });
          }
          toolRounds++;
        }
        const notes = [((performance.now() - started) / 1000).toFixed(1) + " s"];
        if (finish === "length") notes.push("uzunluq limitində kəsildi");
        if (toolCount) notes.push(toolCount + " alət icra edildi");
        if (rag.count) notes.push(rag.count + " bilik bazası mənbəyi");
        if (skills.length) notes.push(skills.length + " Agent Skill aktivləşdirildi");
        if (start) notes.push("yer açmaq üçün köhnə mesajlar göndərilmədi");
        reply.note = notes.join(" · ");
        break;
      } catch (error) {
        const next = history.findIndex((m, i) => i > start && m.role === "user");
        if (!error.tooLong) throw error;
        if (next < 0) throw new Error("Mesaj konteksə sığmır. Daha qısa mətn və ya kiçik fayl göndər.");
        start = next;
        reply.content = "";
        if (chat === current) renderText(body, reply.content);
      }
    }
  } catch (error) {
    if (error.name === "AbortError") reply.note = "Dayandırıldı";
    else { reply.note = error.message; reply.failed = !reply.content; }
  }
  controller = null;
  $("send").textContent = "Göndər";
  save(); render(); toBottom();
}

function retry() {
  if (controller) return;
  current.messages.pop();
  generate();
}
function send() {
  const text = $("input").value.trim();
  if ((!text && !pending.length) || controller) return;
  // A question that never got an answer is replaced instead of being sent twice.
  if (current.messages.at(-1)?.failed) current.messages.splice(-2);
  if (!current.messages.length) current.title = (text || pending[0].name).slice(0, 60);
  current.messages.push({role: "user", content: text, files: pending});
  pending = []; renderAttached();
  $("input").value = ""; grow();
  generate();
}
function grow() {
  const input = $("input");
  input.rows = Math.max(1, Math.min(8, Math.ceil(input.scrollHeight / 24)));
}
function open_(chat) { if (controller) controller.abort(); current = chat; render(); toBottom(true); }

function renderRecentChats() {
  const container = $("recent-chats");
  if (!container) return;
  container.replaceChildren();
  const recent = chats.filter(chat => chat.messages.length).slice(0, 5);
  if (!recent.length) container.append(el("p", "recent-empty", "Hələ söhbət yoxdur."));
  for (const chat of recent) {
    const item = button(chat.title || "Yeni söhbət", () => {
      open_(chat);
      if (matchMedia("(max-width:760px)").matches) closeSidebar();
    });
    item.className = "recent-chat";
    item.setAttribute("aria-current", String(chat === current));
    container.append(item);
  }
  const all = button("Bütün tarixçə", () => { listChats(); $("history").showModal(); });
  all.id = "history-btn";
  all.className = "history-all";
  container.append(all);
}
function listChats() {
  const list = $("chats");
  list.textContent = "";
  chats.filter(c => c.messages.length).forEach(chat => {
    const li = el("li", chat === current ? "on" : "");
    li.append(button(chat.title, () => { open_(chat); $("history").close(); }),
              button("Sil", () => {
                if (!confirm("Bu söhbət silinsin?")) return;
                chats = chats.filter(c => c !== chat);
                if (chat === current) open_(chats[0] || newChat());
                save(); listChats();
              }));
    list.append(li);
  });
  if (!list.children.length) list.append(el("li", "", "Hələ söhbət yoxdur."));
}

$("form").addEventListener("submit", e => { e.preventDefault(); if (controller) controller.abort(); else send(); });
$("input").addEventListener("input", grow);
$("input").addEventListener("keydown", e => {
  const touch = matchMedia("(pointer: coarse)").matches;
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing && !touch) { e.preventDefault(); send(); }
});
$("attach").addEventListener("click", () => $("file").click());
$("rag-add").addEventListener("click", indexRagFiles);
$("skill-import").addEventListener("click", importSkill);
$("skill-install-all").addEventListener("click", installRecommendedSkills);
$("skill-export").addEventListener("click", exportSkillsZip);
$("skill-zip").addEventListener("change", importSkillsZip);
$("monitor-refresh").addEventListener("click", refreshMonitoring);
$("file").addEventListener("change", async e => { await addFiles([...e.target.files]); e.target.value = ""; });
$("new-btn").addEventListener("click", () => {
  if (matchMedia("(max-width:760px)").matches) closeSidebar();
  open_(current.messages.length ? newChat() : current);
  $("input").focus();
});
// Recent-history controls are created dynamically by renderRecentChats().
$("close-history").addEventListener("click", () => $("history").close());
$("export-btn").addEventListener("click", () => {
  const text = current.messages.map(m => (m.role === "user" ? "## Sən\n\n" : "## AI\n\n") + content(m)).join("\n\n");
  const a = el("a");
  a.href = URL.createObjectURL(new Blob([text], {type: "text/markdown"}));
  a.download = "sohbet.md";
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
});
$("settings-btn").addEventListener("click", () => {
  $("key").value = apiKey; $("system").value = settings.system; $("temp").value = settings.temp;
  $("max").value = settings.max; $("stream").checked = settings.stream;
  $("tools").checked = settings.tools; $("rag").checked = settings.rag;
  $("settings").showModal();
  refreshRagDocuments().catch(error => { $("rag-status").textContent = error.message; });
  refreshSkills().catch(error => { $("skill-status").textContent = error.message; });
  refreshMonitoring();
  if ($("section-monitor").open) startMonitoringAutoRefresh();
});
$("cancel-settings").addEventListener("click", () => { $("key").value = ""; $("settings").close(); });
let monitorTimer = null;
function startMonitoringAutoRefresh() {
  stopMonitoringAutoRefresh();
  monitorTimer = setInterval(() => {
    if ($("settings").open && $("section-monitor").open) refreshMonitoring();
    else stopMonitoringAutoRefresh();
  }, 30000);
}
function stopMonitoringAutoRefresh() {
  if (monitorTimer !== null) clearInterval(monitorTimer);
  monitorTimer = null;
}
$("settings").addEventListener("close", stopMonitoringAutoRefresh);
$("save-settings").addEventListener("click", () => {
  const clamp = (v, lo, hi, d) => v === "" || isNaN(v) ? d : Math.min(hi, Math.max(lo, Number(v)));
  apiKey = $("key").value.trim();
  Object.assign(settings, {system: $("system").value, temp: clamp($("temp").value, 0, 2, 0.7),
    max: Math.round(clamp($("max").value, 16, 8192, 1024)), stream: $("stream").checked,
    tools: $("tools").checked, rag: $("rag").checked});
  store.set("localStorage", "pa_settings", settings);
  store.del("localStorage", "pa_key");
  store.del("sessionStorage", "pa_key");
  $("settings").close();
  checkState();
});

function applyTheme(theme) {
  const themes = ["light", "dark", "teal"];
  const selected = themes.includes(theme) ? theme : "light";
  document.documentElement.dataset.theme = selected;
  store.set("localStorage", "pa_theme", selected);
  const next = selected === "light" ? "dark" : selected === "dark" ? "teal" : "light";
  const labels = {light: "Açıq rejim", dark: "Qara rejim", teal: "Mavi-yaşıl rejim"};
  const icons = {light: "☼", dark: "☾", teal: "◈"};
  const control = $("theme-btn");
  if (control) {
    control.textContent = icons[selected];
    control.title = "Cari: " + labels[selected] + " · Növbəti: " + labels[next];
    control.setAttribute("aria-label", "Rəng rejimi: " + labels[selected] + ". Dəyişmək üçün basın.");
  }
}
function cycleTheme() {
  const themes = ["light", "dark", "teal"];
  applyTheme(themes[(themes.indexOf(document.documentElement.dataset.theme) + 1) % themes.length]);
}
function setSidebarExpanded(expanded) {
  const toggle = $("sidebar-toggle");
  if (!toggle) return;
  toggle.setAttribute("aria-expanded", String(expanded));
  toggle.setAttribute("aria-label", expanded ? "Paneli bağla" : "Paneli aç");
  toggle.title = expanded ? "Paneli bağla" : "Paneli aç";
}
function closeSidebar() {
  $("sidebar")?.classList.remove("open");
  $("sidebar-overlay").hidden = true;
  if (!matchMedia("(max-width:760px)").matches) $("app").classList.add("sidebar-closed");
  setSidebarExpanded(false);
}
function openSidebar() {
  if (matchMedia("(max-width:760px)").matches) {
    $("sidebar")?.classList.add("open");
    $("sidebar-overlay").hidden = false;
  }
  else $("app").classList.remove("sidebar-closed");
  setSidebarExpanded(true);
}
$("theme-btn")?.addEventListener("click", cycleTheme);
$("sidebar-toggle")?.addEventListener("click", () => {
  const mobile = matchMedia("(max-width:760px)").matches;
  const isOpen = mobile ? $("sidebar").classList.contains("open") : !$("app").classList.contains("sidebar-closed");
  if (isOpen) closeSidebar();
  else openSidebar();
});
document.addEventListener("keydown", event => {
  if (event.key === "Escape" && $("sidebar").classList.contains("open")) closeSidebar();
});
$("sidebar-close")?.addEventListener("click", closeSidebar);
$("sidebar-overlay")?.addEventListener("click", closeSidebar);
document.querySelectorAll("[data-section]").forEach(node => node.addEventListener("click", () => {
  const section = node.dataset.section;
  document.querySelectorAll("[data-section]").forEach(item => item.classList.toggle("active", item === node));
  if (matchMedia("(max-width:760px)").matches) closeSidebar();
  if (section === "chat") { if ($("settings").open) $("settings").close(); return; }
  const details = $("section-" + section);
  $("settings").showModal();
  if (section === "knowledge") refreshRagDocuments().catch(error => { $("rag-status").textContent = error.message; });
  if (section === "skills") refreshSkills().catch(error => { $("skill-status").textContent = error.message; });
  if (section === "monitor") refreshMonitoring();
  if (details) {
    details.open = true;
    details.scrollIntoView({block: "start", behavior: "smooth"});
  }
  if (section === "monitor") startMonitoringAutoRefresh();
  else stopMonitoringAutoRefresh();
}));
setSidebarExpanded(!matchMedia("(max-width:760px)").matches);
applyTheme(store.get("localStorage", "pa_theme") || "light");
render(); toBottom(true); checkState();
setInterval(checkState, 30000);
