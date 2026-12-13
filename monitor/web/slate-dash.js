/* slate-dash.js - датчики и кнопки на главной Slate.

   Апстрим (app.js) не трогаем: он держит состояние в `let M` на верхнем уровне
   классического скрипта - из другого скрипта это видимая глобальная привязка
   (на window её нет, поэтому читаем через typeof). app.js перерисовывает только
   hero и вкладки, так что своя полоса живёт отдельно и обновляется своим таймером.

   Кнопки:
     Движок  Запустить / Перезапустить / Остановить
     Модель  Загрузить (старт + прогрев) / Выгрузить
   Выгрузка модели = остановка движка: в llama.cpp b13146 нет ни /load, ни /unload
   (проверено на живом сервере - оба 404), модель живёт вместе с процессом.

   Warm/unload use /api/engine/control (compat). Model load uses /api/models/load.
   и на странице, и на сервере. */

"use strict";

const DASH = (() => {
  const GIB = 1024 ** 3;
  const el = id => document.getElementById(id);
  const state = () => (typeof M === "undefined" ? null : M);
  const n = v => typeof v === "number" && isFinite(v);
  const gib = v => n(v) ? (v / GIB).toFixed(1) : "-";
  const clamp01 = v => Math.max(0, Math.min(1, n(v) ? v : 0));
  const int = v => n(v) ? Math.round(v).toLocaleString("en-US") : "-";

  let busy = null;          // выполняющееся действие: кнопки гаснут, пока сервер отвечает
  let note = null;          // результат последнего действия, гаснет сам

  const ACT = {
    switch: { label: "Смена модели", ok: "модель сменена" },
    load: { label: "Загрузка модели", ok: "модель загружена" },
    warm: { label: "Загрузить модель", ok: "модель в VRAM" },
    unload: { label: "Выгрузить модель", ok: "модель выгружена, VRAM свободна" }
  };

  // что спросить перед опасным действием: без confirm сервер откажет
  const ASK = {
    unload: "Выгрузить модель?\n\nllama.cpp не умеет выгружать модель из живого процесса, "
  };

  function card(k, v, sub, opts) {
    const o = opts || {};
    const hot = o.hot ? ` data-hot="${o.hot}"` : "";
    const off = o.off ? ` data-off="1"` : "";
    const title = o.title ? ` title="${String(o.title).replace(/"/g, "&quot;")}"` : "";
    const bar = o.share == null ? ""
      : `<div class="bar"><i style="width:${(clamp01(o.share) * 100).toFixed(1)}%"></i></div>`;
    return `<div class="dcard"${hot}${off}${title}><span class="k">${k}</span>`
      + `<div class="v">${v}${sub ? `<small>${sub}</small>` : ""}</div>${bar}</div>`;
  }

  function cards() {
    const M = state();
    if (!M) return "";
    const hw = M.hardware || {}, st = M.hardware_static || {}, live = M.live || {};
    const g = (hw.gpus || [])[0] || {};
    const slot = (M.slots || [])[0] || {};
    const up = live.state !== "offline";
    const out = [];

    // процессор: % занятости, полное имя - в подсказке карточки
    const cpu = n(hw.cpu) ? hw.cpu : null;
    out.push(card("CPU", cpu == null ? "-" : `${Math.round(cpu)}%`,
      st.logical_cpus ? `${st.logical_cpus} потоков` : "",
      { share: cpu == null ? null : cpu / 100, hot: cpu >= 95 ? 2 : 0, off: !up, title: st.cpu_name || "" }));

    // память
    const ramU = hw.ram_used, ramT = hw.ram_total;
    const ramP = n(ramU) && n(ramT) && ramT ? ramU / ramT : null;
    out.push(card("RAM", n(ramU) ? gib(ramU) : "-", n(ramT) ? `/ ${gib(ramT)}` : "",
      { share: ramP, hot: ramP > 0.92 ? 2 : 0,
        title: n(ramU) && n(ramT) ? `занято ${gib(ramU)} из ${gib(ramT)} GiB` : "" }));

    // видеопамять: 88% - предупреждение, 95% - риск CUDA OOM при догрузке графов
    const vu = g.mem_used, vt = g.mem_total;
    const vp = n(vu) && n(vt) && vt ? vu / vt : null;
    out.push(card("VRAM", n(vu) ? gib(vu) : "-", n(vt) ? `/ ${gib(vt)}` : "",
      { share: vp, hot: vp > 0.95 ? 1 : vp > 0.88 ? 2 : 0, off: !up,
        title: n(vu) && n(vt) ? `занято ${gib(vu)} из ${gib(vt)} GiB, свободно ${gib(vt - vu)} GiB` : "" }));

    // карта: температура, питание, загрузка
    out.push(card("GPU", n(g.temp) ? `${Math.round(g.temp)}°C` : "-",
      n(g.power) ? `${Math.round(g.power)} W` : "",
      { share: n(g.util) ? g.util / 100 : null, hot: n(g.temp) && g.temp >= 83 ? 1 : 0, off: !up }));

    // диск: чтение сейчас - это и есть подкачка весов, когда модель не влезла в VRAM
    out.push(card("Диск", n(hw.disk_read_mb) ? hw.disk_read_mb.toFixed(1) : "-", "MB/s", {}));

    // контекст и слоты
    const cx = slot.ctx_used, nc = slot.n_ctx;
    out.push(card("Контекст", n(cx) ? int(cx) : "-", n(nc) ? `/ ${int(nc)}` : "",
      { share: n(cx) && n(nc) && nc ? cx / nc : null, off: !up }));
    const sl = live.slots || {};
    out.push(card("Слоты", `${sl.active || 0}/${sl.total || 0}`,
      live.queued ? `+${live.queued}` : "",
      { hot: live.queued > 0 ? 2 : 0, off: !up,
        title: live.queued ? `${live.queued} в очереди` : "очередь пуста" }));

    return out.join("");
  }

  function detail() {
    const M = state();
    if (!M) return "";
    const live = M.live || {}, eng = M.engine || {}, srv = M.server || {};
    const prov = M.provider || {};
    const isStrata = prov.provider === "strata";
    const bits = [];
    if (isStrata) bits.push(`<b>Strata</b> · порт ${prov.port || 8081}`);
    if (eng.model) bits.push(`<b>${eng.model}</b>`);
    else if (!isStrata && dashLoadedPath) {
      const lm = dashModels.find(m => normP(m.first_path) === normP(dashLoadedPath));
      bits.push(`<b>${lm ? lm.series : dashLoadedPath.split(/[\\\\/]/).pop()}</b>`);
    } else if (!isStrata && dashRouter && live.state !== "offline") bits.push("Router");
    if (srv.upstream) bits.push(srv.upstream);
    if (live.tok_s) bits.push(`${live.tok_s} tok/s`);
    if (live.state === "offline") bits.push(isStrata ? "Strata не запущена" : "движок не отвечает");
    if (busy) bits.push((ACT[busy] ? ACT[busy].label : busy) + "…");
    else if (note) bits.push(note);
    return bits.join(" · ");
  }

  function word() {
    const M = state();
    if (!M) return ["offline", "Нет связи"];
    const s = (M.live || {}).state || "idle";
    if (busy) return [s, ACT[busy].label + "…"];
    const text = {
      idle: "Простаивает", generating: "Генерация", reading: "Чтение промпта",
      loading: "Загрузка модели", offline: "Движок остановлен", unloaded: "Модель выгружена",
      asleep: "Спит"
    }[s] || s;
    return [s, text];
  }

  function buttons() {
    const M = state();
    const live = (M && M.live) || {};
    const up = !!M && live.state !== "offline";
    const prov = (M && M.provider) || {};
    const isStrata = prov.provider === "strata";
    const working = up && (live.state === "generating" || live.state === "reading" || live.queued > 0);
    const off = a => a === "warm" ? working : (!up || working);
    const b = (a, extra, labelOverride) => {
      const dis = !!busy || off(a);
      const label = labelOverride || (ACT[a] && ACT[a].label) || a;
      return `<button type="button" data-act="${a}"${dis ? " disabled" : ""}`
        + `${busy === a ? ' data-busy="1"' : ""}${extra ? " " + extra : ""}>`
        + `${busy === a ? label + "?" : label}</button>`;
    };
    if (isStrata) {
      return { eng: "", warm: "", unload: "" };
    }
    return {
      eng: "",
      warm: b("warm", 'title="????????? ??????, ????????? ? ?????? ??? ???????: ??????? ??????? ???????????, ????? ???????? ?????????"'),
      unload: b("unload", 'title="????????? ??????: llama.cpp ?? ????? ????????? ? ?? ?????? ????????, ??????? ?????? ????? ??????????"')
    };
  }

  function render() {
    const M = state();
    if (!M) return;
    const [s, label] = word();
    const dot = el("dash-dot");
    if (dot) dot.dataset.s = s;
    const st = el("dash-state");
    if (st) st.textContent = label;
    const d = el("dash-detail");
    if (d) d.innerHTML = detail();
    const c = el("dash-cards");
    if (c) c.innerHTML = cards();
    const parts = buttons();
    for (const [id, html] of [["dash-actions-engine", parts.eng], ["dash-warm-slot", parts.warm], ["dash-unload-slot", parts.unload]]) {
      const slot = el(id);
      if (slot && slot.__sig !== html) { slot.innerHTML = html; slot.__sig = html; }
    }
    syncDashModelSel();
  }

  async function post(action) {
    if (busy) return;
    busy = action; note = null; render();
    try {
      const r = await fetch("api/models/load", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path, confirm: true })
      });
      const j = await r.json().catch(() => ({}));
      const errMsg = (j.error && (j.error.message || (typeof j.error === "string" ? j.error : JSON.stringify(j.error))))
        || (!r.ok ? `HTTP ${r.status}` : "")
        || (j.ok === false ? "load failed" : "");
      if (errMsg) throw new Error(errMsg);
      if (noteEl) noteEl.textContent = (j.unloaded && j.unloaded.length)
        ? `Выгружено: ${j.unloaded.join(", ")}. Загружено: ${j.id || "выбранная модель"}.`
        : `Выбранная модель загружена${j.id ? " (" + j.id + ")" : ""}.`;
    } catch (e) {
      if (noteEl) noteEl.textContent = "Смена модели: " + (e && e.message ? e.message : String(e));
    } finally {
      busy = null;
      dashPendingPath = "";
      await loadDashModels();
      render();
    }
  }

  function pickDashModel(path) {
    dashPendingPath = path || "";
    const noteEl = el("dash-model-note");
    if (!noteEl) return;
    const cur = currentDashPath();
    if (!path) { noteEl.textContent = ""; return; }
    const stP = state() || {};
    const upP = stP.live && stP.live.state !== "offline";
    if (normP(path) === normP(cur)) {
      noteEl.textContent = upP
        ? (dashLoadedPath ? "Эта модель уже загружена." : "Эта модель уже работает.")
        : "Нажмите «Загрузить модель» — движок запустится и загрузит её.";
    } else {
      noteEl.textContent = "Выбрана модель — нажмите «Загрузить модель».";
    }
  }

  function loadBtnDashModel() {
    const sel = el("dash-model-sel"), noteEl = el("dash-model-note");
    const path = dashPendingPath || (sel && sel.value) || "";
    const cur = currentDashPath();
    if (!path) {
      if (noteEl) noteEl.textContent = "Сначала выберите модель в списке рядом с кнопкой.";
      return;
    }
    const st = state() || {};
    const up = st.live && st.live.state !== "offline";
    if (up && normP(path) === normP(cur)) {
      if (dashLoadedPath) { if (noteEl) noteEl.textContent = "Модель уже загружена."; return; }
      if (!dashRouter) { post("warm"); return; }
      // роутер поднят, но модель не загружена: грузим через load
    }
    switchDashModel(path);
  }


  function wire() {
    const a = el("dash-actions");
    if (!a) return;
    a.addEventListener("click", ev => {
      const b = ev.target.closest("button[data-act]");
      if (!b || b.disabled) return;
      const act = b.dataset.act;
      if (act === "warm") { loadBtnDashModel(); return; }
      if (ASK[act] && !window.confirm(ASK[act])) return;
      post(act);
    });
    const sel = el("dash-model-sel");
    if (sel) sel.addEventListener("change", () => pickDashModel(sel.value));
  }

  function start() {
    wire();
    render();
    loadDashModels();
    // состояние приходит по SSE (app.js); свой таймер нужен, чтобы полоса обновилась,
    // даже если SSE молчит: движок остановлен или страница только что открылась
    setInterval(render, 1000);
    setInterval(async () => {
      try {
        const rs = await (await fetch("api/engine/router-state", { cache: "no-store" })).json();
        dashLoadedPath = (rs.loaded && rs.loaded[0] && rs.loaded[0].path) || "";
        dashRouter = !!rs.router;
        render();
      } catch (_) {}
    }, 10000);
  }

  return { start, render };
})();

document.addEventListener("DOMContentLoaded", DASH.start);
