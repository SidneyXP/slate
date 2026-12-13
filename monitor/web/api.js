"use strict";
/* api.js - страница API (/api): ключ доступа. */
const $ = s => document.querySelector(s);
async function apiJson(url, opts) {
  const r = await fetch(url, Object.assign({ cache: "no-store" }, opts || {}));
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error((d.error && d.error.message) || ("HTTP " + r.status));
  return d;
}
const postJson = body => ({ method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
let apiKeyValue = null;
const apikeyStatus = $("#apikey-status"), apikeyVal = $("#apikey-val");
const apikeyShow = $("#apikey-show"), apikeyCopy = $("#apikey-copy");
const apikeyCreate = $("#apikey-create"), apikeyRotate = $("#apikey-rotate");
function renderApiKey(msg) {
  apikeyVal.value = apiKeyValue || "";
  apikeyVal.type = "password";
  apikeyShow.textContent = "Показать";
  apikeyShow.disabled = !apiKeyValue;
  apikeyCopy.disabled = !apiKeyValue;
  apikeyCreate.disabled = !!apiKeyValue;
  apikeyRotate.disabled = !apiKeyValue;
  apikeyStatus.textContent = msg || (apiKeyValue ? "Ключ задан." : "Ключ не задан.");
}
async function loadApiKey() {
  try { const d = await apiJson("api/settings/api-key"); apiKeyValue = d.key || null; }
  catch (_) { apiKeyValue = null; }
  renderApiKey();
}
apikeyShow.onclick = () => {
  const shown = apikeyVal.type === "password";
  apikeyVal.type = shown ? "text" : "password";
  apikeyShow.textContent = shown ? "Скрыть" : "Показать";
};
apikeyCopy.onclick = async () => {
  if (!apiKeyValue) return;
  try { await navigator.clipboard.writeText(apiKeyValue); renderApiKey("Ключ скопирован."); }
  catch (_) { renderApiKey("Буфер обмена недоступен."); }
};
async function issueApiKey(action) {
  try {
    const d = await apiJson("api/settings/api-key/issue", postJson({ action }));
    apiKeyValue = d.key || null;
    renderApiKey("Новый ключ выпущен. Сразу перезапустите движок из раздела «Настройки».");
  } catch (e) { renderApiKey("Не удалось выпустить ключ: " + e.message); }
}
apikeyCreate.onclick = () => issueApiKey("create");
apikeyRotate.onclick = () => {
  if (!confirm("Отозвать текущий ключ и выпустить новый?")) return;
  issueApiKey("rotate");
};
loadApiKey();
