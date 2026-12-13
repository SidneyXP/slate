"use strict";
/* settings.js - страница Settings (/settings): флаги llama-server группами,
   со справкой у каждого параметра, живым предпросмотром команды (серверный
   генератор slate_settings.py), пресетами, черновиком, применением к
   start-engine.bat с диффом/бэкапом и перезапуском движка. */

const $ = s => document.querySelector(s);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

let schema = null, paramsById = {}, paramGroup = {}, values = {}, baseline = {}, basis = "bat";
let batInfo = null, runningInfo = null, draftInfo = null;
let modelMeta = { common: {}, profiles: {} }, modelList = [], selModelPath = "";
let preview = null, previewTimer = null, showAdv = true;
let uiMode = "manual", autoValues = {};

const val = id => values[id] == null ? "" : String(values[id]);
const baseVal = id => baseline[id] == null ? "" : String(baseline[id]);
const isChanged = id => val(id) !== baseVal(id);

async function apiJson(url, opts) {
  const r = await fetch(url, Object.assign({ cache: "no-store" }, opts || {}));
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error((d.error && d.error.message) || ("HTTP " + r.status));
  return d;
}
const postJson = body => ({ method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
function foot(msg, ok) {
  const el = $("#foot");
  el.textContent = msg;
  el.style.color = ok === false ? "var(--err)" : ok ? "var(--ok)" : "";
}

function controlHtml(p) {
  const v = val(p.id);
  if (p.kind === "B2") {
    const seg = (val2, label) =>
      `<button type="button" data-set="${p.id}" data-v="${val2}" aria-pressed="${v === val2}">${label}</button>`;
    return `<div class="seg" role="group" aria-label="${esc(p.label)}">${seg("", "По умолчанию")}${seg("on", "Вкл")}${seg("off", "Выкл")}</div>`;
  }
  if (p.kind === "B1") {
    const seg = (val2, label) =>
      `<button type="button" data-set="${p.id}" data-v="${val2}" aria-pressed="${v === val2}">${label}</button>`;
    return `<div class="seg" role="group" aria-label="${esc(p.label)}">${seg("", "Не задавать")}${seg("on", "Флаг есть")}</div>`;
  }
  if (p.kind === "S") {
    const opts = [`<option value="">по умолчанию (${esc(p.dflt || "")})</option>`]
      .concat((p.opts || []).map(o => `<option value="${esc(o)}"${o === v ? " selected" : ""}>${esc(o)}</option>`));
    return `<select class="inp" data-input="${p.id}" aria-label="${esc(p.label)}">${opts.join("")}</select>`;
  }
  const type = (p.kind === "I" || p.kind === "F") ? "number" : "text";
  const attrs = (p.kind === "I" || p.kind === "F")
    ? ` min="${p.min ?? ""}" max="${p.max ?? ""}" step="${p.step ?? "any"}" inputmode="decimal"` : "";
  return `<input class="inp" type="${type}" data-input="${p.id}" value="${esc(v)}" placeholder="${esc(p.dflt || "")}"${attrs} aria-label="${esc(p.label)}">`
    + (p.unit ? `<span class="unit">${esc(p.unit)}</span>` : "");
}

function rowHtml(p) {
  const changed = isChanged(p.id);
  const helpId = "help-" + p.id;
  const kv = [
    `флаг <b>${esc(p.flag)}</b>${p.neg ? ` / <b>${esc(p.neg)}</b>` : ""}`,
    p.aliases && p.aliases.length ? `алиасы ${esc(p.aliases.join(" "))}` : "",
    `дефолт движка: ${esc(p.dflt || "—")}`,
    p.env ? `env ${esc(p.env)}` : "",
    p.adv ? `расширенный` : "",
  ].filter(Boolean).map(x => `<span>${x}</span>`).join("");
  return `<div class="prow${changed ? " changed" : ""}" data-row="${p.id}">
    <div>
      <span class="plabel">${esc(p.label)} <span class="pflag">${esc(p.flag)}</span></span>
      <span class="pmeta">дефолт движка: ${esc(p.dflt || "—")}${p.adv ? " · расширенный" : ""}${uiMode !== "manual" && autoValues[p.id] ? ' · <span style="color:var(--accent)">авто-подбор по ТТХ</span>' : ""}</span>
    </div>
    <div class="pctrl">${controlHtml(p)}</div>
    <button type="button" class="phelp-btn" data-help="${p.id}" aria-expanded="false" aria-controls="${helpId}" title="Справка">?</button>
    <div class="phelp" id="${helpId}" hidden>${esc(p.help)}<div class="kvline">${kv}</div></div>
  </div>`;
}

function groupChanged(g) { return g.params.filter(p => isChanged(p.id)).length; }

function render() {
  if (!schema) return;
  const q = ($("#pq").value || "").toLowerCase().trim();
  const nav = [], sections = [];
  const autoSet = new Set(schema.auto_keys || []);
  for (const g of schema.groups) {
    const visible = g.params.filter(p => {
      if (uiMode !== "manual" && !autoSet.has(p.id)) return false;
      if (p.adv && !showAdv && !q) return false;
      if (!q) return true;
      return (p.id + " " + p.flag + " " + p.label + " " + p.help).toLowerCase().includes(q);
    });
    const changed = groupChanged(g);
    if (uiMode === "manual" || visible.length) {
      const cnt = changed ? changed + " изм." : (uiMode === "manual" ? g.params.length : visible.length);
      nav.push(`<a href="#grp-${g.id}"><span>${esc(g.title)}</span><span class="cnt${changed ? " changed" : ""}">${cnt}</span></a>`);
    }
    if (!visible.length) continue;
    sections.push(`<section class="param-group card" id="grp-${g.id}">
      <div class="pg-head" style="display:flex;justify-content:space-between;gap:14px;align-items:start">
        <div><h2>${esc(g.title)}</h2><p>${esc(g.desc)}</p></div>
        <button type="button" class="btn small ghost" data-reset-group="${g.id}" title="Вернуть параметры группы к базовому конфигу">К базовому</button>
      </div>
      ${visible.map(rowHtml).join("")}
    </section>`);
  }
  $("#set-nav").innerHTML = nav.join("");
  $("#set-main").innerHTML = sections.length
    ? `<div style="display:flex;flex-direction:column;gap:18px">${sections.join("")}</div>`
    : `<p class="note">По запросу ничего не найдено.</p>`;
}

async function refreshPreview() {
  try {
    preview = await apiJson("api/settings/preview", postJson({ values }));
  } catch (e) {
    preview = null;
    $("#cmd").textContent = "Ошибка предпросмотра: " + e.message;
    return;
  }
  const cut = preview.bat_text ? preview.bat_text.split(/llama-server\.exe/i) : null;
  $("#cmd").textContent = cut && cut.length > 1
    ? cut.slice(1).join("llama-server.exe")
        .split("\n").map(s => s.replace(/\s*\^\s*$/, "").trim()).filter(Boolean).join("\n")
    : preview.command;
  const errs = preview.errors || [], warns = preview.warnings || [];
  $("#msgs").innerHTML =
    errs.map(x => `<div class="err">⛔ ${esc(x)}</div>`).join("")
    + warns.map(x => `<div class="warn">⚠ ${esc(x)}</div>`).join("")
    + (!errs.length && !warns.length ? `<div class="ok">Команда валидна.</div>` : "");
  $("#apply").disabled = errs.length > 0;
}
function schedulePreview() {
  clearTimeout(previewTimer);
  previewTimer = setTimeout(refreshPreview, 320);
}

/* ---- модель: общие настройки + per-модель профиль ---- */
const COMMON_GROUPS = new Set(["cpu", "server", "logging", "router"]);
const normPath = p => String(p || "").replace(/\//g, "\\").replace(/[\\]+$/, "").toLowerCase();
const isCommonKey = id => id === "alias" || COMMON_GROUPS.has(paramGroup[id] || "");
const profileFor = path => (modelMeta.profiles || {})[normPath(path)] || null;
const batModelPath = () => (batInfo && batInfo.values && batInfo.values.model) || "";
const selIsBatModel = () => !!selModelPath && normPath(selModelPath) === normPath(batModelPath());

function effectiveFor(path) {
  if (!path) return Object.assign({}, (batInfo && batInfo.values) || {});
  const batVals = (batInfo && batInfo.values) || {};
  const eff = {};
  for (const [k, v] of Object.entries(batVals)) if (isCommonKey(k)) eff[k] = v;
  if (modelMeta.common && Object.keys(modelMeta.common).length)
    Object.assign(eff, modelMeta.common);
  const prof = profileFor(path);
  if (prof) Object.assign(eff, prof.values || {});
  else if (normPath(batVals.model) === normPath(path))
    for (const [k, v] of Object.entries(batVals))
      if (!isCommonKey(k) && k !== "model" && k !== "hf_repo" && k !== "hf_file") eff[k] = v;
  eff.model = path; eff.hf_repo = ""; delete eff.hf_file;
  return eff;
}

async function refreshMeta() {
  try {
    const f = await apiJson("api/settings");
    batInfo = f.bat; draftInfo = f.draft;
    modelMeta = f.model_meta || modelMeta;
  } catch (_) {}
}

async function loadModelOptions(prefer) {
  let models = [];
  try {
    const d = await apiJson("api/catalog/local");
    models = d.models || [];
  } catch (_) {}
  modelList = models;
  const sel = $("#model-sel");
  if (!sel) return;
  const opts = [];
  const add = (path, label) => {
    if (path && !opts.some(o => normPath(o.path) === normPath(path))) opts.push({ path, label });
  };
  for (const m of models) {
    if (m.draft || m.aux || /dflash|-mtp|mtp[-_.]|eagle|draft|vocab|mmproj|refusal/i.test(String(m.series || "") + " " + String(m.first_path || ""))) continue;
    const prof = profileFor(m.first_path);
    add(m.first_path, `${m.series}${m.quant ? " · " + m.quant : ""}`
      + `${m.active ? " — работающая модель" : ""}`
      + `${prof ? " · настройки сохранены" : ""}`);
  }
  const bp = batModelPath();
  const have = p => opts.some(o => normPath(o.path) === normPath(p));
  if (bp && !have(bp)) add(bp, bp + " (прописана в start-engine.bat)");
  if (prefer && !have(prefer)) add(prefer, prefer);
  sel.innerHTML = opts.length
    ? opts.map(o => `<option value="${esc(o.path)}">${esc(o.label)}</option>`).join("")
    : `<option value="">— загруженных моделей нет —</option>`;
  const active = (models.find(m => m.active) || {}).first_path || "";
  const want = prefer || (bp && have(bp) ? bp : active) || (opts[0] && opts[0].path) || "";
  const hit = opts.find(o => normPath(o.path) === normPath(want));
  selModelPath = hit ? hit.path : want;
  sel.value = selModelPath;
  updateModelNote();
}

function updateModelNote() {
  const n = $("#model-note");
  if (!n) return;
  if (!selModelPath) { n.textContent = ""; return; }
  const prof = profileFor(selModelPath);
  n.textContent = prof
    ? "настройки модели сохранены (удалятся вместе с ней)"
    : (selIsBatModel()
        ? "профиль ещё не сохранён: значения из start-engine.bat"
        : "профиля нет: только общие + дефолты движка");
}

function applyModelSelection(path, silent) {
  selModelPath = path;
  setBasis("bat", true);
  values = effectiveFor(path);
  baseline = Object.assign({}, values);
  $("#basis-info").textContent = (batInfo && batInfo.path) || "";
  updateModelNote();
  if (!silent) { render(); refreshPreview(); }
}

function setBasis(name, silent) {
  if (uiMode !== "manual") {
    /* смена базы несовместима с авто-подбором: значения пересчитаны под другую
       модель/процесс - честно выходим в Ручной, иначе баннер врал бы о подборе */
    uiMode = "manual";
    autoValues = {};
    $("#mode-banner").hidden = true;
    document.querySelectorAll("#uimode button").forEach(b =>
      b.setAttribute("aria-pressed", String(b.dataset.uimode === "manual")));
  }
  basis = name;
  document.querySelectorAll("#basis button").forEach(b =>
    b.setAttribute("aria-pressed", String(b.dataset.basis === name)));
  const src = name === "running" ? runningInfo : batInfo;
  baseline = Object.assign({}, (src && src.values) || {});
  values = Object.assign({}, baseline);
  $("#basis-info").textContent = name === "running"
    ? (runningInfo ? `pid ${runningInfo.pid}` : "процесс не найден")
    : (batInfo && batInfo.exists ? batInfo.path : "файл не найден");
  if (!silent) { render(); refreshPreview(); }
}

function renderPresets() {
  $("#presets").innerHTML = (schema.presets || []).map(pr =>
    `<button type="button" class="chip" data-preset="${esc(pr.id)}" title="${esc(pr.desc)}">${esc(pr.label)}</button>`).join("");
}
$("#presets").addEventListener("click", e => {
  const b = e.target.closest("[data-preset]"); if (!b) return;
  const pr = (schema.presets || []).find(x => x.id === b.dataset.preset);
  if (!pr) return;
  if (uiMode !== "manual") {
    /* пресет-дельта правит и скрытые в авто-режиме ключи - показываем полный список */
    uiMode = "manual";
    autoValues = {};
    $("#mode-banner").hidden = true;
    document.querySelectorAll("#uimode button").forEach(x =>
      x.setAttribute("aria-pressed", String(x.dataset.uimode === "manual")));
  }
  for (const [k, v] of Object.entries(pr.values || {})) values[k] = v;
  render(); refreshPreview();
  foot(`Пресет «${pr.label}» применён к значениям (ещё не записан).`);
});

/* ---- режимы: Ручной (полный список) и авто-подбор по ТТХ ---- */
async function setUiMode(m) {
  uiMode = m;
  document.querySelectorAll("#uimode button").forEach(b =>
    b.setAttribute("aria-pressed", String(b.dataset.uimode === m)));
  if (m === "manual") {
    $("#mode-banner").hidden = true;
    autoValues = {};
    const src = basis === "running" ? runningInfo : batInfo;
    baseline = (basis === "bat" && selModelPath)
      ? effectiveFor(selModelPath)
      : Object.assign({}, (src && src.values) || {});
    render();
    foot("Режим «Ручной»: показан полный перечень параметров. Текущие значения сохранены.");
    return;
  }
  try {
    const hfParts = String(values.hf_repo || "").split(":");
    const spec = values.hf_repo
      ? { kind: "remote", repo: hfParts[0], quant: hfParts[1] || "" }
      : (values.model ? { kind: "local", path: values.model } : { kind: "current" });
    const rec = await apiJson("api/setup/recommend", postJson({ mode: m, model: spec }));
    autoValues = rec.auto || {};
    baseline = Object.assign({}, rec.values);
    values = Object.assign({}, rec.values);
    $("#mode-banner-title").textContent = `Режим «${rec.label}» · ${rec.model_label}`;
    $("#mode-banner-text").textContent =
      (rec.notes || []).slice(0, 3).join(" ")
      + ((rec.warnings || []).length ? " Внимание: " + rec.warnings.join(" ") : "");
    $("#mode-banner").hidden = false;
    render();
    refreshPreview();
    foot(`Режим «${rec.label}»: ключевые параметры пересчитаны по ТТХ этой машины и модели. Правки руками поверх — ваши.`);
  } catch (e) {
    uiMode = "manual";
    document.querySelectorAll("#uimode button").forEach(b =>
      b.setAttribute("aria-pressed", String(b.dataset.uimode === "manual")));
    $("#mode-banner").hidden = true;
    render();
    foot("Не удалось подобрать режим: " + e.message, false);
  }
}
$("#uimode").addEventListener("click", e => {
  const b = e.target.closest("[data-uimode]"); if (!b) return;
  setUiMode(b.dataset.uimode);
});

/* ---- provider (Strata / llama.cpp) ---- */
let providerState = null;

function openConfirm(title, text, yesLabel) {
  $("#confirm-title").textContent = title;
  $("#confirm-text").textContent = text;
  $("#confirm-yes").textContent = yesLabel || "Подтвердить";
  $("#confirm-msg").textContent = "";
  const d = $("#confirm");
  d.showModal();
  return new Promise(res => { window.__confirmResolve = res; });
}

function bindConfirmDialog() {
  const form = $("#confirm-form");
  if (!form || form.__bound) return;
  form.__bound = true;
  form.addEventListener("submit", e => {
    e.preventDefault();
    $("#confirm").close();
    window.__confirmResolve && window.__confirmResolve(true);
    window.__confirmResolve = null;
  });
  $("#confirm-no").onclick = () => { $("#confirm").close(); window.__confirmResolve && window.__confirmResolve(false); window.__confirmResolve = null; };
  $("#confirm").onclick = e => { if (e.target === e.currentTarget) { e.currentTarget.close(); window.__confirmResolve && window.__confirmResolve(false); window.__confirmResolve = null; } };
}

function provMsg(text, ok) {
  const el = $("#prov-msg");
  if (!el) return;
  el.textContent = text || "";
  el.style.color = ok === false ? "var(--err)" : ok ? "var(--ok)" : "";
}

function renderProvider() {
  const s = providerState || {};
  const cfg = s.config || {};
  const kind = cfg.provider || "llama.cpp";
  const rL = $("#prov-llama"), rS = $("#prov-strata");
  if (rL) rL.checked = kind === "llama.cpp";
  if (rS) rS.checked = kind === "strata";
  const setv = (id, v) => { const el = $(id); if (el && document.activeElement !== el) el.value = v == null ? "" : String(v); };
  setv("#prov-exe", cfg.strata_exe || "");
  setv("#prov-port", cfg.strata_port || 8081);
  setv("#prov-args", (cfg.strata_args || []).join(" "));
  const auto = $("#prov-autostart"); if (auto) auto.checked = !!cfg.autostart;
  const fields = $("#prov-strata-fields");
  if (fields) fields.style.opacity = kind === "strata" ? "1" : "0.55";
  const st = $("#prov-status");
  if (st) {
    if (kind === "strata") {
      const bits = [];
      bits.push(s.installed ? ("установлен " + (s.version || "")) : "не установлен");
      bits.push(s.running ? "запущен" : "не запущен");
      if (s.model) bits.push("модель " + s.model);
      if (s.port) bits.push("порт " + s.port);
      st.textContent = bits.join(" · ");
      st.style.color = s.running ? "var(--ok)" : "var(--fg-3)";
    } else {
      st.textContent = "активен llama.cpp (локальные GGUF)";
      st.style.color = "var(--fg-3)";
    }
  }
}

async function loadProvider() {
  try {
    providerState = await apiJson("api/provider");
    renderProvider();
  } catch (e) {
    provMsg("Не удалось загрузить статус провайдера: " + e.message, false);
  }
}

function collectProviderPayload(confirm) {
  const kind = $("#prov-strata") && $("#prov-strata").checked ? "strata" : "llama.cpp";
  const args = String($("#prov-args") ? $("#prov-args").value : "").trim().split(/\s+/).filter(Boolean);
  const port = parseInt($("#prov-port") ? $("#prov-port").value : "8081", 10) || 8081;
  return {
    confirm: !!confirm,
    provider: kind,
    strata_exe: $("#prov-exe") ? $("#prov-exe").value.trim() : "",
    strata_port: port,
    strata_args: args,
    autostart: !!($("#prov-autostart") && $("#prov-autostart").checked),
  };
}

async function saveProvider() {
  const payload = collectProviderPayload(false);
  const toStrata = payload.provider === "strata";
  const title = toStrata ? "Переключить движок на Strata?" : "Переключить движок на llama.cpp?";
  const text = toStrata
    ? "Slate перестанет использовать локальный llama-server (8082) и будет проксировать запросы в Strata на выбранном порту. Моделями управляет сам Strata. Активные генерации llama.cpp будут остановлены только если вы отдельно остановите движок."
    : "Slate вернётся к локальному llama-server (GGUF). Strata можно будет остановить отдельно.";
  const ok = await openConfirm(title, text, "Сохранить");
  if (!ok) return;
  provMsg("Сохранение…");
  try {
    const r = await fetch("api/provider", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(collectProviderPayload(true)) });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error((d.error && d.error.message) || ("HTTP " + r.status));
    provMsg("Сохранено. Перезагрузка…", true);
    setTimeout(() => location.reload(), 400);
  } catch (e) {
    provMsg("Ошибка: " + e.message, false);
  }
}

async function testProvider() {
  provMsg("Проверка…");
  try {
    const r = await fetch("api/provider/test", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({}) });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error((d.error && d.error.message) || ("HTTP " + r.status));
    const bits = [];
    bits.push(d.reachable ? "запущен" : "не запущен");
    if (d.version) bits.push("версия " + d.version);
    if (d.model) bits.push("модель " + d.model);
    if (d.error) bits.push(String(d.error));
    provMsg(bits.join(" · "), d.reachable && !d.error);
    await loadProvider();
  } catch (e) {
    provMsg("Ошибка: " + e.message, false);
  }
}

async function installProvider() {
  const ok = await openConfirm("Установить Strata?", "Slate скачает pinned-артефакт Strata и распакует его в tools/strata/. Это займёт время.", "Установить");
  if (!ok) return;
  provMsg("Установка запущена…");
  try {
    const r = await fetch("api/provider/install", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ confirm: true }) });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error((d.error && d.error.message) || ("HTTP " + r.status));
    const jid = d.job;
    const poll = async () => {
      const jr = await fetch("api/provider/install/" + encodeURIComponent(jid), { cache: "no-store" });
      const job = await jr.json().catch(() => ({}));
      if (job.status === "done") { provMsg("Strata установлена: " + (job.exe || ""), true); await loadProvider(); return; }
      if (job.status === "failed") { provMsg("Установка не удалась: " + (job.error || "ошибка"), false); return; }
      provMsg("Установка: " + (job.status || "..."));
      setTimeout(poll, 1500);
    };
    poll();
  } catch (e) {
    provMsg("Ошибка: " + e.message, false);
  }
}

function bindProviderUi() {
  bindConfirmDialog();
  const save = $("#prov-save"); if (save) save.onclick = saveProvider;
  const test = $("#prov-test"); if (test) test.onclick = testProvider;
  const inst = $("#prov-install"); if (inst) inst.onclick = installProvider;
  for (const id of ["#prov-llama", "#prov-strata"]) {
    const el = $(id); if (el) el.onchange = () => { const kind = $("#prov-strata") && $("#prov-strata").checked ? "strata" : "llama.cpp"; if (providerState) { providerState.config = providerState.config || {}; providerState.config.provider = kind; renderProvider(); } };
  }
}

async function init() {
  try {
    bindProviderUi();
    loadProvider();
    const d = await apiJson("api/settings");
    schema = d.schema;
    batInfo = d.bat;
    runningInfo = d.running;
    draftInfo = d.draft;
    for (const g of schema.groups) for (const p of g.params) { paramsById[p.id] = p; paramGroup[p.id] = g.id; }
    modelMeta = d.model_meta || { common: {}, profiles: {} };
    setBasis(batInfo && batInfo.exists ? "bat" : "running", true);
    let picked = "", preferModel = "", isRemote = false, setupVals = null;
    try {
      const mp = sessionStorage.getItem("slate.modelPath");
      const hr = sessionStorage.getItem("slate.hfRepo");
      if (mp) { preferModel = mp; picked = "Подставлен --model из каталога моделей"; sessionStorage.removeItem("slate.modelPath"); }
      else if (hr) { values.hf_repo = hr; delete values.model; isRemote = true; picked = `Подставлен --hf-repo ${hr} из каталога (квант уточните в справке hf-repo)`; sessionStorage.removeItem("slate.hfRepo"); }
      const sv = sessionStorage.getItem("slate.setupValues");
      if (sv) {
        setupVals = JSON.parse(sv);
        if (setupVals.model) preferModel = setupVals.model;
        sessionStorage.removeItem("slate.setupValues");
        picked = (picked ? picked + " · " : "") + "Подставлены значения из мастера установки (режим «Ручной» — полный список)";
      }
    } catch (_) {}
    await loadModelOptions(preferModel || null);
    if (!isRemote && selModelPath) applyModelSelection(selModelPath, true);
    if (setupVals) values = Object.assign({}, values, setupVals);
    if (isRemote) updateModelNote();
    $("#load-draft").hidden = !draftInfo;
    renderPresets();
    render();
    refreshPreview();
    if (picked) foot(picked, true);
  } catch (e) {
    $("#set-main").innerHTML = `<p class="note" style="color:var(--err)">Не удалось загрузить настройки: ${esc(e.message)}</p>`;
  }
}

/* ---- события правок ---- */
$("#set-main").addEventListener("click", e => {
  const segBtn = e.target.closest("[data-set]");
  if (segBtn) {
    values[segBtn.dataset.set] = segBtn.dataset.v;
    setBasisRefreshRow(segBtn.dataset.set);
    render();
    refreshPreview();
    /* после перерисовки вернуть фокус к ряду нельзя дёшево - сегмент и так виден */
    return;
  }
  const helpBtn = e.target.closest("[data-help]");
  if (helpBtn) {
    const box = document.getElementById("help-" + helpBtn.dataset.help);
    const open = box.hidden;
    box.hidden = !open;
    helpBtn.setAttribute("aria-expanded", String(open));
    return;
  }
  const resetG = e.target.closest("[data-reset-group]");
  if (resetG) {
    const g = schema.groups.find(x => x.id === resetG.dataset.resetGroup);
    for (const p of g.params) values[p.id] = baseVal(p.id);
    render(); refreshPreview();
  }
});
function setBasisRefreshRow() { /* render() всё перерисует; заглушка для читаемости потока */ }
$("#set-main").addEventListener("change", e => {
  const inp = e.target.closest("[data-input]");
  if (!inp) return;
  values[inp.dataset.input] = inp.value.trim();
  render(); refreshPreview();
});
$("#set-main").addEventListener("input", e => {
  const inp = e.target.closest("[data-input]");
  if (!inp || inp.tagName === "SELECT") return;
  /* живой ввод без полной перерисовки: только превью; changed-точки обновит change/render */
  values[inp.dataset.input] = inp.value.trim();
  schedulePreview();
});
$("#basis").addEventListener("click", e => {
  const b = e.target.closest("[data-basis]"); if (!b) return;
  setBasis(b.dataset.basis);
});
$("#pq").addEventListener("input", render);
$("#model-sel").addEventListener("change", e => {
  const path = e.target.value;
  if (normPath(path) === normPath(selModelPath)) return;
  const dirty = Object.keys(paramsById).some(isChanged);
  if (dirty && !confirm("Есть несохранённые изменения настроек другой модели. Переключиться и потерять их?")) {
    e.target.value = selModelPath;
    return;
  }
  applyModelSelection(path);
  foot("Редактируется модель: " + path);
});
$("#adv").addEventListener("change", e => { showAdv = e.target.checked; render(); });

/* ---- действия боковой панели ---- */
$("#copy-cmd").onclick = async () => {
  const txt = preview ? preview.command : "";
  try { await navigator.clipboard.writeText(txt); foot("Команда скопирована.", true); }
  catch (_) { foot("Буфер обмена недоступен в этом браузере.", false); }
};
$("#download-bat").onclick = () => {
  if (!preview) return;
  let text = preview.bat_text || "";
  if (!text.startsWith("@echo")) text = "@echo off\n" + text;
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([text], { type: "text/plain" }));
  a.download = "start-engine.bat";
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 4000);
};
$("#save-draft").onclick = async () => {
  try {
    const d = await apiJson("api/settings/save-draft", postJson({ values }));
    $("#load-draft").hidden = false;
    await refreshMeta();
    if (selModelPath) await loadModelOptions(selModelPath);
    foot("Черновик сохранён в slate.settings.json (Slate). В профиль модели он не записан — для этого «Применить» / «Сохранить для модели».", true);
  } catch (e) { foot("Не удалось сохранить черновик: " + e.message, false); }
};
$("#load-draft").onclick = () => {
  if (!draftInfo || !draftInfo.values) return;
  values = Object.assign({}, draftInfo.values);
  if (values.model && !values.hf_repo) loadModelOptions(values.model);
  render(); refreshPreview();
  foot("Черновик загружен в редактор (ещё не записан в .bat).");
};
$("#reset-all").onclick = () => {
  values = Object.assign({}, baseline);
  render(); refreshPreview();
  foot("Возвращено к базовому конфигу.");
};

/* ---- Apply: дифф -> confirm -> запись с бэкапом ---- */
$("#apply").onclick = async () => {
  await refreshPreview();
  if (!preview) return;
  if ((preview.errors || []).length) {
    foot("Сначала исправьте ошибки: " + preview.errors.join("; "), false);
    return;
  }
  const inactive = !!selModelPath && !selIsBatModel()
    && values.model && normPath(values.model) === normPath(selModelPath) && !values.hf_repo;
  $("#apply-msg").textContent = "";
  $("#apply-title").textContent = inactive ? "Сохранить настройки для модели?" : "Применить к start-engine.bat?";
  $("#apply-sub").textContent = inactive
    ? "Будут сохранены как метаданные выбранной модели (удалятся вместе с ней). start-engine.bat и работающий движок не изменятся; при загрузке этой модели настройки применятся."
    : "Будет создан бэкап, затем файл перезаписан. Работающий движок продолжит со старыми флагами до рестарта.";
  $("#apply-diff").textContent = inactive
    ? `Модель: ${selModelPath}\nНастройки (кроме общих) будут привязаны к этой модели. Общие настройки (CPU, сервер, логи, alias) обновятся для всех моделей.`
    : (preview.changed
      ? (preview.diff || "(дифф недоступен)")
      : "Изменений относительно start-engine.bat нет — записывать нечего.");
  $("#apply-yes").textContent = inactive ? "Сохранить для модели" : "Записать файл";
  const anyChanged = Object.keys(paramsById).some(isChanged);
  $("#apply-yes").disabled = inactive ? !anyChanged : !preview.changed;
  $("#apply-dlg").showModal();
};
$("#apply-no").onclick = () => $("#apply-dlg").close();
$("#apply-dlg").onclick = e => { if (e.target === e.currentTarget) e.currentTarget.close(); };
$("#apply-form").addEventListener("submit", async e => {
  e.preventDefault();
  $("#apply-msg").textContent = "Записываем…";
  try {
    if (selModelPath && !selIsBatModel()
        && values.model && normPath(values.model) === normPath(selModelPath)) {
      /* модель не прописана в bat: только её метаданные, файл запуска не трогаем */
      await apiJson("api/settings/model-profile", postJson({ path: selModelPath, values, confirm: true }));
      $("#apply-dlg").close();
      baseline = Object.assign({}, values);
      await refreshMeta();
      await loadModelOptions(selModelPath);
      render();
      foot("Настройки модели сохранены как метаданные (удалятся вместе с ней). start-engine.bat не изменён.", true);
      return;
    }
    const d = await apiJson("api/settings/apply", postJson({ values, confirm: true }));
    $("#apply-dlg").close();
    foot(d.backup ? `start-engine.bat записан. Бэкап: ${d.backup}. Нужен рестарт движка.` : "Файл записан.", true);
    /* новая база = только что записанный .bat */
    const fresh = await apiJson("api/settings");
    batInfo = fresh.bat;
    modelMeta = fresh.model_meta || modelMeta;
    draftInfo = fresh.draft;
    if (basis === "bat") { baseline = Object.assign({}, batInfo.values || {}); }
    if (selModelPath) await loadModelOptions(selModelPath);
    render();
  } catch (err) {
    $("#apply-msg").textContent = "Ошибка: " + err.message;
  }
});

/* ---- Restart движка ---- */
$("#restart").onclick = () => { $("#restart-msg").textContent = ""; $("#restart-dlg").showModal(); };
$("#restart-no").onclick = () => $("#restart-dlg").close();
$("#restart-dlg").onclick = e => { if (e.target === e.currentTarget) e.currentTarget.close(); };
$("#restart-form").addEventListener("submit", async e => {
  e.preventDefault();
  const msg = $("#restart-msg");
  const btn = $("#restart-yes");
  btn.disabled = true;
  msg.textContent = "Останавливаем и поднимаем движок из start-engine.bat… (до ~90 с)";
  try {
    const d = await apiJson("api/settings/restart", postJson({ confirm: true }));
    if (d.error) {
      msg.textContent = "Рестарт не выполнен: " + d.error;
      foot(d.error, false);
    } else if (d.ok) {
      msg.textContent = `Движок отвечает (${d.health}), подождали ${Math.round(d.waited_s)} с. Следите за прогревом на панели.`;
      foot("Движок перезапущен и отвечает.", true);
    } else {
      msg.textContent = "Стартовый скрипт запущен, но /health пока не ответил — смотрите вкладку «Журналы» на главной странице.";
      foot("Движок не ответил за 90 с — проверьте журнал движка.", false);
    }
  } catch (err) {
    msg.textContent = "Ошибка рестарта: " + err.message;
  }
  btn.disabled = false;
});

$("#host").textContent = location.host;
init();


