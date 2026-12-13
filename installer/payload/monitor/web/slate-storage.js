"use strict";
/* slate-storage.js - sessionStorage для страниц Slate.
   Ключи переименованы из старых; при первом чтении значение один раз
   переносится под новое имя, чтобы сохранённый ключ API и вкладка не
   потерялись у тех, кто уже пользовался панелью. */
const SLATE_STORE_LEGACY = {
  "slate.key": "basalt.key",
  "slate.tab3": "basalt.tab3",
};

function slateStoreGet(key) {
  const legacy = SLATE_STORE_LEGACY[key];
  try {
    let value = sessionStorage.getItem(key);
    if (value === null && legacy) {
      const old = sessionStorage.getItem(legacy);
      if (old !== null) {
        sessionStorage.setItem(key, old);
        value = old;
      }
    }
    return value;
  } catch (_) {
    return null;
  }
}

function slateStoreSet(key, value) {
  try { sessionStorage.setItem(key, value); } catch (_) { /* private mode */ }
}