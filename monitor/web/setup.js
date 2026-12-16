"use strict";
/* setup.js - мастер установки (/setup): анализ ТТХ -> режим -> модель -> подбор флагов.
   Подбор считает сервер (slate_settings.recommend по заголовку GGUF и профилю машины);
   применение переиспользует те же эндпоинты, что страница Settings. */

const $ = s => document.querySelector(s);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmtN = n => Number(n || 0).toLocaleString("en-US");
const gb = n => !n ? "—" : (n / 1024 ** 3).toFixed(1) + " ГиБ";

let profileData = null, machine = null, mode = "balanced";
let selection = { kind: "current", label: "" };
let rec = null, localModels = [], remoteDetail = null;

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

/* ---- шаги ---- */
let step = 1;
function showStep(n) {
  step = n;
  for (let i = 1; i <= 4; i++) $("#wiz-" + i).hidden = i !== n;
  document.querySelectorAll("#steps li").forEach(li => {
    const k = +li.dataset.step;
    li.dataset.state = k < n ? "done" : k === n ? "now" : "";
    if (k < n) li.querySelector(".n").textContent = "✓"; else li.querySelector(".n").textContent = k;
  });
  if (n === 2 && !document.getElementById("pane-remote3").hidden
      && !document.querySelector("#remote-repos .pick-row")) loadWindow();
  if (n === 4) computeRecommend();
}
document.querySelectorAll("[data-next]").forEach(b => b.onclick = () => showStep(+b.dataset.next));
document.querySelectorAll("[data-back]").forEach(b => b.onclick = () => showStep(+b.dataset.back));

/* «Далее» на шаге модели активна только после выбора модели и кванта */
function hasPickedModel() {
  if (selection.kind === "local") return !!selection.path;
  if (selection.kind === "remote") return !!(selection.repo && selection.series);
  return !!(profileData && profileData.current && profileData.current.model_path);
}
function updateNextModel() {
  const b = document.getElementById("next-model");
  if (b) b.disabled = !hasPickedModel();
}

/* ---- шаг 1: профиль ---- */
function specCard(k, v, s) {
  return `<div class="spec"><div class="k">${esc(k)}</div><div class="v">${esc(v)}</div>${s ? `<div class="s">${esc(s)}</div>` : ""}</div>`;
}
async function loadProfile() {
  $("#profile-grid").innerHTML = `<p class="note">Измеряем…</p>`;
  try {
    const d = await apiJson("api/setup/profile");
    profileData = d;
    const p = d.profile;
    machine = p;
    const gpus = p.gpus && p.gpus.length ? p.gpus : [];
    const gpuCards = gpus.length
      ? gpus.map((g, i) => specCard("GPU " + (i + 1), g.name || "?", gb(g.vram_bytes))).join("")
      : specCard("GPU", "не видна", "подбор уйдёт в CPU-режим");
    $("#profile-grid").innerHTML =
      specCard("Процессор", p.cpu_name || "—", `${p.cpu_physical || "?"} физических · ${p.cpu_logical || "?"} логических ядер`)
      + specCard("RAM", gb(p.ram_bytes), `свободно сейчас: ${gb(p.ram_available)}`)
      + gpuCards
      + specCard("Драйвер / CUDA", `${p.driver || "—"} / ${p.cuda || "—"}`, d.current && d.current.build ? "llama.cpp " + d.current.build : "")
      + specCard("Диск моделей", gb(p.disk && p.disk.free), `свободно из ${gb(p.disk && p.disk.total)}`)
      + specCard("Движок сейчас", d.current && d.current.model_path ? (d.current.model_path.split(/[\\/]/).pop()) : "не отвечает", d.current && d.current.n_ctx ? "контекст сервера: " + fmtN(d.current.n_ctx) : "");
    $("#profile-note").textContent = gpus.length
      ? "Бюджет VRAM для подбора: самая большая карта минус запас режима (графы, браузер, чужие приложения на той же карте)."
      : "Видеокарта не видна Slate (NVML): мастер подберёт CPU-конфигурацию. Если GPU есть - проверьте драйвер NVIDIA.";
    if (d.current && d.current.model_path) {
      selection = { kind: "current", label: "Текущая модель сервера" };
    }
  } catch (e) {
    $("#profile-grid").innerHTML = `<p class="note" style="color:var(--err)">Не удалось измерить машину: ${esc(e.message)}</p>`;
  }
  updateNextModel();
}
$("#reprofile").onclick = loadProfile;

/* ---- шаг 2: режим ---- */
$("#mode-cards").addEventListener("click", e => {
  const b = e.target.closest("[data-mode]"); if (!b) return;
  mode = b.dataset.mode;
  document.querySelectorAll("#mode-cards .mode-card").forEach(x => x.setAttribute("aria-pressed", String(x === b)));
  markRecommendedQuant();
});

/* ---- шаг 3: модель ---- */
document.querySelector(".tabs-seg").addEventListener("click", e => {
  const b = e.target.closest("button[data-tab]"); if (!b) return;
  document.querySelectorAll(".tabs-seg button").forEach(x => x.setAttribute("aria-selected", String(x === b)));
  $("#pane-local3").hidden = b.dataset.tab !== "local";
  $("#pane-remote3").hidden = b.dataset.tab !== "remote";
  // вкладка Hugging Face раньше открывалась пустой: список появлялся только после
  // нажатия «Найти». Теперь при первом открытии сразу показываем популярные GGUF
  // (запрос может быть пустым - каталог отдаёт топ по загрузкам), а «Найти» уточняет.
  if (b.dataset.tab === "remote" && !$("#remote-repos").querySelector(".pick-row")) loadWindow();
});

async function loadLocalPicks() {
  try {
    const d = await apiJson("api/catalog/local");
    localModels = d.models || [];
    const usable = localModels.filter(m => !(m.draft || m.aux
      || /dflash|-mtp|mtp[-_.]|eagle|draft|vocab|mmproj|refusal/i.test(m.series + " " + m.first_path)));
    const curPath = profileData && profileData.current && profileData.current.model_path;
    $("#local-picks").innerHTML = (usable.length ? usable.map(m => {
      const draft = false;
      const on = !draft && curPath && m.first_path.toLowerCase() === String(curPath).toLowerCase();
      const checked = !draft && (selection.kind === "local" && selection.path === m.first_path
        || (!selection.path && selection.kind === "current" && on));
      return `<div class="pick-row" role="radio" tabindex="0" aria-checked="${checked}"
          ${draft ? 'data-draft="1" aria-disabled="true" style="opacity:.55" title="Draft-модель для speculative decoding — не основная модель"' : ""}
          data-local="${esc(m.first_path)}" data-label="${esc(m.series)}">
        <span class="dot"></span>
        <span><span style="font-family:var(--font-mono);font-size:13px">${esc(m.series)}</span>
        <span class="mmeta" style="display:block;font-family:var(--font-mono);font-size:12px;color:var(--fg-3)">${esc(m.dir)} · ${gb(m.total_size)}${m.quant ? " · " + esc(m.quant) : ""}${m.shards > 1 ? " · " + m.shards + " шарда" : ""}</span></span>
        ${draft ? `<span class="badge warn">драфт, не модель</span>` : ""}
        ${on ? `<span class="badge accent">сейчас на сервере</span>` : ""}
      </div>`;
    }).join("") : `<p class="note">${localModels.length ? "Загруженных основных моделей нет (draft и вспомогательные файлы скрыты). Скачайте модель во вкладке Hugging Face." : "Локальных GGUF нет. Скачайте модель во вкладке Hugging Face или положите файл в папку моделей."}</p>`);
  } catch (e) {
    $("#local-picks").innerHTML = `<p class="note" style="color:var(--err)">Не удалось просканировать модели: ${esc(e.message)}</p>`;
  }
  updateNextModel();
}
$("#local-picks").addEventListener("click", e => {
  const row = e.target.closest("[data-local]"); if (!row) return;
  if (row.dataset.draft) {
    foot("Это draft-модель для speculative decoding — её нельзя выбрать как основную.", false);
    return;
  }
  selection = { kind: "local", path: row.dataset.local, label: row.dataset.label };
  document.querySelectorAll("#local-picks .pick-row").forEach(x => x.setAttribute("aria-checked", String(x === row)));
  updateNextModel();
});

/* ---- каталог Hugging Face: окно по популярности/новизне + догрузка квантов пачками ---- */
const RW = { ids: [], meta: new Map(), annot: new Map(), page: 0, size: 10, hasNext: false,
             sort: "downloads", dir: -1, q: "", loading: false, done: 0, total: 0, run: 0, openRepo: "",
             scanned: 0, matched: 0, engine: "" };

const FIT_TIER = { vram: 0, fit: 1, mmap: 2, big: 3 };
const FIT_LABEL = { vram: ["ok", "влезает в VRAM"], fit: ["ok", "влезает (VRAM+RAM)"],
                    mmap: ["warn", "только mmap"], big: ["err", "не влезает"] };
const day = s => { const d = new Date(s || ""); return isNaN(d) ? "—" : d.toLocaleDateString("ru-RU"); };

function rowHtml(id) {
  const m = RW.meta.get(id) || {};
  const a = RW.annot.get(id);
  const metric = (key, html) => (key === RW.sort || (key === "downloads" && RW.sort === "trend")) ? `<b style="color:var(--fg)">${html}</b>` : html;
  const pop = metric("downloads", fmtN(m.downloads));
  const cre = metric("new", day(m.created_at));
  let badges = `<span class="badge" style="opacity:.6">кванты…</span>`;
  // движок репозитория приходит из annotate (engines); [] = только компаньоны
  const eng = a && Array.isArray(a.engines) ? engineBadges(a.engines.length ? a.engines : ["aux"]) : "";
  if (a && a.best) {
    const v = FIT_LABEL[a.verdict] || ["", "нет данных"];
    const size = `${esc(a.best.quant || a.best.series)} · ${gb(a.best.size)}`;
    badges = eng + engineMetaMark(a.engine_basis) + `<span class="badge" title="${esc((a.best.fit && a.best.fit[1]) || "")}">${metric("size", size)}</span>`
      + `<span class="badge ${v[0]}">${v[1]}</span>`;
  } else if (a && a.error) {
    badges = `<span class="badge err" title="${esc(a.error)}">нет данных</span>`;
  }
  const arrow = RW.dir < 0 ? "↓" : "↑";
  // описание справа: две аккуратные строки - архитектура/контекст и лицензия/кванты
  const a1 = a && a.arch ? esc(a.arch) : "";
  const a2 = a && a.ctx ? esc(`ctx ${Math.round(a.ctx / 1024)}K`) : "";
  const l1 = [a1, a2].filter(Boolean).join(" · ") || esc(m.pipeline || "");
  const l2 = [a && a.license ? esc(a.license) : "", a && a.quants ? `${a.quants} ${esc(a.quants_word || "квантов")}` : ""]
    .filter(Boolean).join(" · ");
  const desc = (l1 || l2)
    ? `<span class="rdesc"><b>${l1 || "—"}</b>${l2 ? `<i>${l2}</i>` : ""}</span>`
    : `<span class="rdesc dim">нет данных</span>`;
  return `<div class="pick-row rrow" role="radio" tabindex="0" aria-checked="${selection.kind === "remote" && selection.repo === id}" data-repo="${esc(id)}">
    <span class="dot"></span>
    <span><span style="font-family:var(--font-mono);font-size:13px">${esc(id)}</span>
    <span class="mmeta" style="display:block;font-family:var(--font-mono);font-size:12px;color:var(--fg-3)">${arrow} ${pop} · ${cre} ${m.license ? "· " + esc(m.license) : ""} ${m.gated ? "· gated" : ""}</span>
    <span class="mmeta" style="display:flex;gap:6px;flex-wrap:wrap;margin-top:4px">${badges}</span></span>${desc}
  </div>`;
}

function engineEmptyNote() {
  if (!RW.engine) {
    return "Под фильтр ничего не подошло — включите «не влезает» или измените запрос.";
  }
  if (RW.engine === "ik_llama") {
    return "У ik_llama.cpp нет официальных сборок и закреплённых квантов в реестре: модели для него в выдаче Hugging Face не определить. Слот помечен «нет сборки» в «Компонентах».";
  }
  return `Под фильтр по движку «${ENGINE_LABEL[RW.engine] || RW.engine}» ничего не подошло: измените запрос или страницу.`;
}

function renderRemote() {
  const box = $("#remote-repos");
  const on = new Set([...document.querySelectorAll("#rfilters input[data-fit]:checked")].map(i => i.dataset.fit));
  const val = id => {
    const a = RW.annot.get(id), m = RW.meta.get(id) || {};
    if (RW.sort === "downloads" || RW.sort === "trend") return m.downloads || 0;
    if (RW.sort === "new") return Date.parse(m.created_at || "") || 0;
    return a && a.best ? a.best.size : -1;          // без квантов - в конец
  };
  const shown = RW.ids.filter(id => {
    const a = RW.annot.get(id);
    const fitOk = !a || a.verdict === "unknown" || on.has(a.verdict);
    if (!RW.engine) return fitOk;
    // фильтр по движку: пока репозиторий не разобран, движок неизвестен
    return fitOk && !!a && a.engine_hint === RW.engine;
  }).sort((x, y) => (val(x) - val(y)) * RW.dir);
  box.innerHTML = shown.map(id => {
    const row = rowHtml(id);
    if (id !== RW.openRepo) return row;
    const d = QUANT_CACHE.get(id);
    const block = !d ? `<div class="rquant"><p class="note">Читаем файлы репозитория…</p></div>`
      : d.error ? `<div class="rquant"><p class="note" style="color:var(--err)">${esc(d.error)}</p></div>`
      : quantBlockHtml(d);
    return row + block;
  }).join("") || `<p class="note">${esc(engineEmptyNote())}</p>`;
  text_page();
}

function text_page() {
  const info = $("#rpage-info");
  if (!info) return;
  const total = RW.loading ? `${RW.done}/${RW.total}`
    : (RW.scanned ? `${RW.ids.length} из ${RW.scanned} проверенных` : `${RW.ids.length}`);
  info.textContent = `стр. ${RW.page + 1} · ${total}`;
  $("#rprev").disabled = RW.page === 0;
  $("#rnext").disabled = !RW.hasNext;
}

async function annotateChunk(chunk, run) {
  try {
    const d = await apiJson("api/catalog/annotate", postJson({ repos: chunk }));
    if (run !== RW.run) return;
    for (const row of d.items || []) {
      RW.annot.set(row.id, row);
      // деталь знает точные загрузки/дату/лицензию даже когда поиск их не прислал
      const m = RW.meta.get(row.id) || {};
      if (row.downloads) m.downloads = row.downloads;
      if (row.created_at) m.created_at = row.created_at;
      if (row.license) m.license = row.license;
      if (row.pipeline) m.pipeline = row.pipeline;
      RW.meta.set(row.id, m);
    }
  } catch (e) {
    for (const id of chunk) RW.annot.set(id, { id, error: e.message, verdict: "none", best: null });
  }
  RW.done += chunk.length;
  renderRemote();
}

async function loadWindow() {
  const run = ++RW.run;
  const box = $("#remote-repos");
  box.innerHTML = `<p class="note">Ищем на Hugging Face…</p>`;
  RW.loading = true; RW.done = 0; RW.total = 0; RW.ids = []; RW.meta.clear(); RW.annot.clear();
  text_page();
  try {
    // Strata-паки бывают и image-text-to-text (Inkling/Hy4): жёсткий pipeline
    // отрезал бы их. Для Strata пул ищем по тегу движка на сервере (engine=).
    const p = new URLSearchParams({ q: RW.q,
                                   pipeline: RW.engine === "strata" ? "" : "text-generation",
                                   limit: String(RW.size),
                                   page: String(RW.page),
                                   sort: RW.sort === "trend" ? "trend"
                                       : RW.sort === "new" ? "createdAt" : "downloads" });
    if (RW.engine) p.set("engine", RW.engine);
    // Фильтр памяти считает сервер: страница = size ПОДХОДЯЩИХ репозиториев, а не
    // первые size популярных, из которых потом отсеивается почти всё. Когда включены
    // все тиры, фильтровать нечего - лишний разбор HF не нужен.
    const fits = [...document.querySelectorAll("#rfilters input[data-fit]:checked")].map(i => i.dataset.fit);
    if (fits.length < 4) p.set("fit", fits.join(","));
    const d = await apiJson("api/catalog/window?" + p.toString());
    if (run !== RW.run) return;
    RW.ids = (d.items || []).map(i => i.id);
    RW.meta = new Map((d.items || []).map(i => [i.id, i]));
    RW.hasNext = !!d.has_next;
    RW.total = RW.ids.length;
    RW.scanned = d.scanned || 0;
    RW.matched = d.matched || 0;
    if (!RW.ids.length) {
      RW.loading = false;
      box.innerHTML = `<p class="note">Ничего не нашлось.</p>`;
      text_page();
      return;
    }
    renderRemote();
    // кванты считаем пачками: страница появляется сразу, бейджи заполняются по мере готовности
    const chunks = [];
    for (let i = 0; i < RW.ids.length; i += 50) chunks.push(RW.ids.slice(i, i + 50));
    let next = 0;
    const worker = async () => {
      while (next < chunks.length) {
        const c = chunks[next++];
        await annotateChunk(c, run);
      }
    };
    await Promise.all([worker(), worker()]);
  } catch (e) {
    box.innerHTML = `<p class="note" style="color:var(--err)">Каталог недоступен: ${esc(e.message)}</p>`;
  } finally {
    RW.loading = false;
    renderRemote();
  }
}

// фильтр памяти теперь считает сервер (fit в /api/catalog/window): меняя тиры,
// перезагружаем страницу, иначе на экране останется прежняя выборка
$("#rfilters").addEventListener("change", () => { RW.page = 0; loadWindow(); });
$("#rengine").addEventListener("change", e => {
  RW.engine = e.target.value;
  const note = $("#rengine-note");
  if (note) note.hidden = !RW.engine;
  // движок меняет серверный пул (тег HF), а не только бейджи: перезагружаем окно
  RW.page = 0;
  loadWindow();
});
$("#rsort").value = RW.sort;
$("#rsort").addEventListener("change", e => { RW.sort = e.target.value; RW.page = 0; loadWindow(); });
$("#rdir").addEventListener("click", e => {
  RW.dir = -RW.dir;
  e.currentTarget.textContent = RW.dir < 0 ? "↓" : "↑";
  e.currentTarget.title = RW.dir < 0 ? "по убыванию" : "по возрастанию";
  renderRemote();
});
$("#rpage").addEventListener("change", e => { RW.size = +e.target.value; RW.page = 0; loadWindow(); });
$("#rprev").addEventListener("click", () => { if (RW.page > 0) { RW.page--; loadWindow(); } });
$("#rnext").addEventListener("click", () => { if (RW.hasNext) { RW.page++; loadWindow(); } });
$("#rsearch").onclick = () => { RW.q = $("#rq").value.trim(); RW.page = 0; loadWindow(); };
$("#rq").addEventListener("keydown", e => { if (e.key === "Enter") { RW.q = $("#rq").value.trim(); RW.page = 0; loadWindow(); } });

const isDraftSeries = g => !!(g && (g.draft || /dflash|-mtp|mtp[-_.]|eagle|draft|vocab|mmproj|refusal/i.test(String(g.series || ""))));
/* Strata-пак - не модель llama.cpp: мастер настраивает start-engine.bat, поэтому
   такие группы можно скачать (страница Models), но не выбрать здесь. */
const isStrataGroup = g => !!(g && (g.engine === "strata" || g.kind === "strata" || String(g.series || "").toLowerCase().endsWith(".strata")));

function recommendedSeries() {
  const groups = ((remoteDetail && remoteDetail.groups) || [])
    .filter(g => !isDraftSeries(g) && !isStrataGroup(g));
  if (!groups.length) return "";
  // по умолчанию — самый крупный квант, который полностью влезает в VRAM:
  // тот же критерий, что у серверного бейджа «Полностью в VRAM» (fit_hint).
  const inVram = groups.filter(g => g.fit && g.fit[0] === "vram");
  if (inVram.length) return inVram.reduce((a, b) => (b.total_size > a.total_size ? b : a)).series;
  // в VRAM целиком не влезает ничего — берём самый маленький, чтобы было с чего начать
  return groups.reduce((a, b) => (b.total_size < a.total_size ? b : a)).series;
}

function fitBadge(fit) {
  if (!fit) return "";
  const cls = fit[2] === "ok" ? "ok" : fit[2] === "warn" ? "warn" : "err";
  return `<span class="badge ${cls}">${esc(fit[1])}</span>`;
}

/* ---- движки моделей: бейджи на карточке репозитория и на квантах ----
   llama.cpp - нейтральный, Strata - свой оттенок, компаньон (mmproj/PLE/vocab)
   - приглушённый пунктирный: это не самостоятельная модель. */
const ENGINE_TITLE = {
  "llama.cpp": "Запускается движком llama.cpp",
  strata: "Запускается движком Strata",
  prism: "Читается форком PrismML (PQ2_0/PTQ1_0/PQ2_0M)",
  upstream: "Читается официальной сборкой upstream llama.cpp",
  ik_llama: "ik_llama.cpp: официальных Windows-сборок нет",
  aux: "Вспомогательный файл или репозиторий без самостоятельной модели",
};
const ENGINE_LABEL = {
  "llama.cpp": "llama.cpp", strata: "Strata", prism: "PrismML",
  upstream: "llama.cpp upstream", ik_llama: "ik_llama.cpp", aux: "компаньон",
};
function engineBadge(kind, title) {
  if (!kind) return "";
  const llamaFamily = kind === "llama.cpp" || kind === "prism" || kind === "upstream";
  const cls = kind === "strata" ? "engine-strata" : llamaFamily ? "engine-llama" : "engine-aux";
  const label = ENGINE_LABEL[kind] || kind;
  return `<span class="badge ${cls}" title="${esc(title || ENGINE_TITLE[kind] || "")}">${esc(label)}</span>`;
}
function engineBadges(kinds) {
  return (kinds || []).map(k => engineBadge(k)).join("");
}
/* Точный движок известен только у Strata (.strata-паки); у остальных он выведен
   по метаданным Hugging Face — теги и имя кванта из таблицы реестра, потому что
   типы тензоров HF не отдаёт. Так и помечаем результат в UI. */
function engineMetaMark(basis) {
  if (basis !== "metadata") return "";
  return `<span class="badge" style="opacity:.7" title="Движок определён по метаданным Hugging Face (теги и имена квантов): типы тензоров в GGUF HF не отдаёт. Точно — только Strata, по расширению .strata.">по метаданным</span>`;
}
function groupEngineKind(g) {
  if (!g) return "";
  if (g.aux) return "aux";
  // движок группы приходит из API (engine_hint реестра): PrismML, upstream, Strata
  if (g.engine_hint) return g.engine_hint;
  const series = String(g.series || "").toLowerCase();
  if (g.engine === "strata" || g.kind === "strata" || series.endsWith(".strata")) return "strata";
  if (g.engine === "llama.cpp" || g.kind === "llama.cpp" || series.endsWith(".gguf")) return "upstream";
  return "upstream";                   // группы каталога — только GGUF-кванты и Strata-паки
}

/* кванты разворачиваются прямо под выбранной моделью (аккордеон), а не отдельным
   блоком внизу: так сразу видно, к какой модели относится квант */
const QUANT_CACHE = new Map();

function quantBlockHtml(d) {
  const tierOf = f => f === "vram" ? "vram" : f === "ram" ? "fit" : f;
  const onFits = new Set([...document.querySelectorAll("#rfilters input[data-fit]:checked")].map(i => i.dataset.fit));
  const all = (d.groups || []).filter(g => !isDraftSeries(g));
  // Фильтр движка Strata (шаг 2) делает Strata-пак выбираемым: его запустит
  // провайдер Strata. При других фильтрах пак остаётся заблокированным.
  const strataOn = RW.engine === "strata";
  const selectable = all.filter(g => strataOn || !isStrataGroup(g));
  const vis = all.filter(g => !g.fit || onFits.has(tierOf(g.fit[0])));
  const recSeries = recommendedSeries();
  const rows = vis.map(g => {
    const draft = isDraftSeries(g);
    const strata = isStrataGroup(g);
    const isRec = !draft && !strata && g.series === recSeries;
    const checked = !draft && (strataOn || !strata) && selection.kind === "remote" && selection.repo === d.id && selection.series === g.series;
    const off = draft
      ? 'data-draft="1" aria-disabled="true" style="opacity:.55" title="Draft-модель для speculative decoding — не основная модель"'
      : strata && !strataOn
        ? 'data-strata="1" aria-disabled="true" style="opacity:.55" title="Strata-пакет: выберите фильтр движка «Strata» (шаг 2), чтобы выбрать его здесь; для llama.cpp он скачивается на странице Models и запускается провайдером Strata"'
        : "";
    return `<div class="pick-row qrow" role="radio" tabindex="0" aria-checked="${checked}"
        ${off}
        data-series="${esc(g.series)}" data-repo="${esc(d.id)}" data-label="${esc(g.series)}">
      <span class="dot"></span>
      <span style="font-family:var(--font-mono);font-size:12px">${esc(g.series)}
        <span class="dim" style="color:var(--fg-3);font-size:11.5px">· ${gb(g.total_size)}${g.files.length > 1 ? " · " + g.files.length + " шарда" : ""}${g.quant ? " · " + esc(g.quant) : ""}</span></span>
      <span style="display:flex;gap:6px;flex-wrap:wrap;justify-content:flex-end">
        ${engineBadge(groupEngineKind(g))}
        ${engineMetaMark(g.engine_basis)}
        ${isRec ? `<span class="badge ok" title="Самый крупный квант, влезающий в бюджет режима на вашей VRAM">рекомендуемый</span>` : ""}
        ${draft ? `<span class="badge warn">драфт, не модель</span>` : ""}
        ${fitBadge(g.fit)}
      </span>
    </div>`;
  }).join("");
  return `<div class="rquant">
    <div class="rq-head">Кванты: <b>${esc(d.id)}</b><span class="dim"> · выбран рекомендуемый, можно переопределить</span></div>
    ${rows || (selectable.length
      ? '<p class="note">Нет квантов под включённые фильтры памяти — включите нужные тиры выше.</p>'
      : all.length
        ? '<p class="note">В репозитории нет GGUF-квантов для llama.cpp — только Strata-паки. Выберите фильтр движка «Strata» (шаг 2), чтобы выбрать пак здесь, или скачайте его на странице Models: такие пакеты запускает провайдер Strata.</p>'
        : '<p class="note">GGUF-файлов нет.</p>')}
  </div>`;
}

async function openRepo(id) {
  RW.openRepo = id;
  selection = { kind: "remote", repo: id, series: "", label: id };
  updateNextModel();
  remoteDetail = QUANT_CACHE.get(id) || null;
  renderRemote();
  if (!QUANT_CACHE.has(id)) {
    try {
      QUANT_CACHE.set(id, await apiJson("api/catalog/model?repo=" + encodeURIComponent(id)));
    } catch (err) {
      QUANT_CACHE.set(id, { id, error: err.message, groups: [] });
    }
  }
  remoteDetail = QUANT_CACHE.get(id);
  const groups = (remoteDetail && remoteDetail.groups) || [];
  if (groups.length && !selection.series) {
    const rec = recommendedSeries();
    const tierOf2 = f => f === "vram" ? "vram" : f === "ram" ? "fit" : f;
    const onFits2 = new Set([...document.querySelectorAll("#rfilters input[data-fit]:checked")].map(i => i.dataset.fit));
    // При фильтре движка Strata пак выбираем и авто-подставляем (самый крупный),
    // при остальных - как раньше: только GGUF-кванты.
    const strataOn = RW.engine === "strata";
    const vis = groups.filter(x => !isDraftSeries(x) && (strataOn || !isStrataGroup(x)) && (!x.fit || onFits2.has(tierOf2(x.fit[0]))));
    const strataVis = vis.filter(isStrataGroup);
    const g = strataOn && strataVis.length
      ? strataVis.reduce((a, b) => (b.total_size > a.total_size ? b : a))
      : vis.find(x => x.series === rec) || vis[0];
    if (g) selection = { kind: "remote", repo: id, series: g.series, label: id + " · " + g.series };
  }
  renderRemote();
  updateNextModel();
}

$("#remote-repos").addEventListener("click", e => {
  const q = e.target.closest("[data-series]");
  if (q) {
    if (q.dataset.draft) {
      foot("Это draft-модель для speculative decoding — её нельзя выбрать как основную. Выберите квант основной модели.", false);
      return;
    }
    if (q.dataset.strata) {
      foot("Это Strata-пакет: его запускает провайдер Strata. Выберите фильтр движка «Strata» (шаг 2), чтобы выбрать его здесь, или скачайте пакет на странице Models.", false);
      return;
    }
    selection = { kind: "remote", repo: q.dataset.repo, series: q.dataset.series,
                  label: q.dataset.repo + " · " + q.dataset.series };
    renderRemote();
    updateNextModel();
    return;
  }
  const row = e.target.closest(".pick-row[data-repo]");
  if (!row) return;
  if (RW.openRepo === row.dataset.repo) { RW.openRepo = ""; remoteDetail = null; renderRemote(); return; }
  openRepo(row.dataset.repo);
});
function markRecommendedQuant() { if (RW.openRepo) renderRemote(); }

/* ---- шаг 4: подбор и применение ---- */
function selectionSpec() {
  if (selection.kind === "local") return { kind: "local", path: selection.path };
  if (selection.kind === "remote") return { kind: "remote", repo: selection.repo, series: selection.series };
  return { kind: "current" };
}

/* нужна ли загрузка: выбрана удалённая модель, а её файлов ещё нет в папке моделей */
function repoDirName(repo) {
  return String(repo || "").replace("/", "__").replace(/[^\w.\-]+/g, "_");
}
function dirBase(p) {
  return String(p || "").replace(/[\\/]+$/, "").split(/[\\/]/).pop() || "";
}
function selectedGroup() {
  const det = QUANT_CACHE.get(selection.repo) || remoteDetail;
  return ((det && det.groups) || []).find(g => g.series === selection.series) || null;
}
function needsDownload() {
  if (selection.kind !== "remote" || !selection.repo || !selection.series) return false;
  const want = repoDirName(selection.repo).toLowerCase();
  const dirs = (localModels || []).filter(m => dirBase(m.dir).toLowerCase() === want);
  if (!dirs.length) return true;
  const g = selectedGroup();
  const names = ((g && g.files) || []).map(f => String(f.name || "").toLowerCase()).filter(Boolean);
  if (!names.length) return false;      // папка уже есть, деталей кванта нет - качать нечего
  const have = new Set();
  dirs.forEach(m => (m.files || []).forEach(f => have.add(String(f.name).toLowerCase())));
  return !names.every(n => have.has(n));
}

async function computeRecommend() {
  const body = $("#rec-body");
  body.innerHTML = `<p class="note">Считаем подбор под вашу машину и модель…</p>`;
  try {
    rec = await apiJson("api/setup/recommend", postJson({ mode, model: selectionSpec() }));
  } catch (e) {
    body.innerHTML = `<p class="note" style="color:var(--err)">Подбор не удался: ${esc(e.message)}. Проверьте шаг 3 или откройте Ручные настройки.</p>`;
    rec = null;
    return;
  }
  const est = rec.estimates || {};
  const estLine = [
    est.ctx ? `контекст ${fmtN(est.ctx)}` : "",
    est.kv_gib != null ? `KV ~${est.kv_gib} ГиБ` : "",
    est.budget_gib != null ? `бюджет под веса ${est.budget_gib} ГиБ` : "",
    est.size_gib ? `веса модели ${est.size_gib} ГиБ` : "",
    est.cache_type ? `KV-тип ${est.cache_type}` : "",
    est.ncmoe != null ? `экспертов на CPU: ${est.ncmoe} слоёв` : "",
  ].filter(Boolean).join(" · ");
  const cmdFrag = (rec.bat_text || "").split("llama-server.exe").pop()
    .split("\n").map(s => s.replace(/\s*\^\s*$/, "").trim()).filter(Boolean).join("\n");
  body.innerHTML = `
    <p style="margin-bottom:10px"><b>${esc(rec.model_label)}</b>
    <span class="dim" style="color:var(--fg-3)">· режим «${esc(rec.label)}»</span></p>
    ${estLine ? `<p class="note" style="font-family:var(--font-mono);margin-bottom:10px">${esc(estLine)}</p>` : ""}
    <ul style="margin:0 0 12px;padding-left:18px" class="note">
      ${(rec.notes || []).map(n => `<li style="margin:4px 0">${esc(n)}</li>`).join("")}
    </ul>
    <div class="msg-list" style="margin-bottom:12px">
      ${(rec.errors || []).map(x => `<div class="err">⛔ ${esc(x)}</div>`).join("")}
      ${(rec.warnings || []).map(x => `<div class="warn">⚠ ${esc(x)}</div>`).join("")}
    </div>
    <pre class="cmd-box">${esc(cmdFrag || rec.command)}</pre>`;
  $("#apply-rec").disabled = !!(rec.errors || []).length;
}

$("#copy-rec").onclick = async () => {
  if (!rec) return;
  try { await navigator.clipboard.writeText(rec.command); foot("Команда скопирована.", true); }
  catch (_) { foot("Буфер обмена недоступен.", false); }
};
$("#apply-rec").onclick = async () => {
  if (!rec) return;
  const dl = needsDownload();
  $("#apply-msg").textContent = "";
  let diff = rec.changed ? (rec.diff || "(дифф недоступен)") : "Изменений нет.";
  if (dl) {
    // Честный дифф: с загрузкой в .bat попадёт путь в папке моделей, а не --hf-repo,
    // поэтому спрашиваем превью у сервера с теми значениями, которые реально уйдут
    // в api/settings/apply (см. обработчик apply-form).
    const g = selectedGroup();
    const first = (g && g.files && g.files[0] && g.files[0].name) || "";
    const modelsDir = String((profileData && profileData.profile && profileData.profile.models_dir) || "")
      .replace(/[\\/]+$/, "");
    const values = Object.assign({}, rec.values, {
      model: modelsDir + "\\" + repoDirName(selection.repo) + "\\" + first.replace(/\//g, "\\"),
      hf_repo: "" });
    try {
      const pv = await apiJson("api/settings/preview", postJson({ values }));
      diff = pv.changed ? (pv.diff || "(дифф недоступен)") : "Изменений нет.";
    } catch (_) { /* превью недоступно - показываем дифф подбора */ }
    $("#apply-msg").textContent = "Модель скачивается в папку models; настройки применятся сразу, движок запускайте после завершения загрузки.";
  }
  $("#apply-diff").textContent = diff;
  $("#apply-dlg").showModal();
};
$("#apply-form").addEventListener("submit", async e => {
  e.preventDefault();
  if (!rec) return;
  const dl = needsDownload();
  const yes = $("#apply-yes");
  let values = rec.values;
  let jobId = "";
  try {
    yes.disabled = true;
    if (dl) {
      const g = selectedGroup();
      if (!g) throw new Error("не нашёл выбранный квант в деталях репозитория — откройте модель на шаге «Модель» заново");
      $("#apply-msg").textContent = "Запускаем скачивание…";
      const job = await apiJson("api/catalog/download", postJson({
        repo: selection.repo,
        files: g.files.map(f => ({ name: f.name, size: f.size || 0 })) }));
      jobId = job.id;
      const first = (g.files[0] && g.files[0].name) || "";
      const dest = String(job.dest_dir || "").replace(/[\\/]+$/, "");
      values = Object.assign({}, rec.values, { model: dest + "\\" + first.replace(/\//g, "\\"), hf_repo: "" });
    }
    $("#apply-msg").textContent = "Записываем…";
    await apiJson("api/settings/apply", postJson({ values, confirm: true }));
    $("#apply-dlg").close();
    try { if (jobId) sessionStorage.setItem("slate.dlJob", jobId); } catch (_) {}
    location.href = "models";
  } catch (err) {
    $("#apply-msg").textContent = "Ошибка: " + err.message;
  } finally {
    yes.disabled = false;
  }
});
$("#apply-no").onclick = () => $("#apply-dlg").close();
$("#apply-dlg").onclick = e => { if (e.target === e.currentTarget) e.currentTarget.close(); };

/* ---- установка/обновление компонентов (Task 9) ---- */
const COMP = { items: [], busy: false, run: 0, pending: null, focus: "" };

function compBadge(it) {
  if (it.status === "missing") return `<span class="badge">не установлено</span>`;
  if (it.status === "no-build") return `<span class="badge" title="${esc(it.update_note || "")}">нет сборки</span>`;
  if (it.status === "restarting") return `<span class="badge warn">перезапускается</span>`;
  if (it.status === "dirty") return `<span class="badge err" title="${esc((it.self_update || {}).warning || "")}">локальные изменения</span>`;
  if (it.status === "diverged") return `<span class="badge err" title="${esc((it.self_update || {}).error || "")}">расхождение с origin</span>`;
  if (it.status === "update-available") return `<span class="badge warn">есть обновление</span>`;
  if (it.status === "up-to-date") return `<span class="badge ok">актуально</span>`;
  if (it.status === "unknown") return `<span class="badge err" title="${esc(it.latest_error || "")}">не удалось проверить</span>`;
  return `<span class="badge ok">установлено</span>`;
}

function compLatestBadge(it) {
  if (it.latest_error && !it.latest_version && !it.packages_updates) {
    return `<span class="badge err" title="${esc(it.latest_error)}">не удалось проверить</span>`;
  }
  if (it.id === "packages") {
    if (it.packages_updates) return `<span class="badge warn"><span>обновления</span>: ${esc(String(it.packages_updates))}</span>`;
    if (it.latest_checked) return `<span class="badge ok">актуально</span>`;
    return "";
  }
  if (it.latest_version) {
    const cls = it.status === "update-available" ? "warn" : "";
    return `<span class="badge ${cls}" title="последняя версия"><span>доступно</span> <b style="font-weight:600">${esc(it.latest_version)}</b></span>`;
  }
  if (it.latest_error) return `<span class="badge err" title="${esc(it.latest_error)}">не удалось проверить</span>`;
  return "";
}

function compSlateButtons(it) {
  const dis = COMP.busy ? " disabled" : "";
  const su = it.self_update || {};
  let label = "Обновить и перезапустить";
  if (su.mode === "git" && su.behind) {
    label = `<span>Обновить и перезапустить</span> <b>+${esc(String(su.behind))}</b>`;
  }
  const upd = `<button type="button" class="btn small solid" data-slate-update="1"${dis}>${label}</button>`;
  const roll = it.rollback_available
    ? `<button type="button" class="btn small ghost" data-slate-rollback="1" title="${esc("вернуть " + (it.rollback_label || "предыдущую версию"))}"${dis}>Откатить</button>`
    : "";
  return upd + roll;
}

function compInstallButton(it) {
  if (it.id === "slate") return compSlateButtons(it);
  if (it.id === "python" && it.python_staged) {
    const dis = COMP.busy ? " disabled" : "";
    return `<button type="button" class="btn small solid" data-slate-restart="python"${dis}>Применить и перезапустить</button>`;
  }
  if (it.update_disabled) {
    return `<button type="button" class="btn small" disabled title="${esc(it.update_note || "обновление недоступно")}">Обновить компонент</button>`;
  }
  const hasLatest = !!(it.latest_version || it.packages_updates);
  const newer = it.status === "update-available";
  const target = hasLatest ? "latest" : "pinned";
  const partialPkgs = it.id === "packages" && it.packages_installed < it.packages_total;
  let label;
  if (!it.installed || partialPkgs) label = "Установить";
  else if (it.id === "packages") label = "Обновить пакеты";
  else if (newer && (it.latest_version || it.pinned_version)) {
    const to = it.latest_version || it.pinned_version;
    label = `<span>Обновить до</span> <b>${esc(to)}</b>`;
  } else label = "Переустановить";
  const dis = COMP.busy ? " disabled" : "";
  return `<button type="button" class="btn small solid" data-install="${esc(it.id)}" data-target="${target}"${dis}>${label}</button>`;
}

function compSwitchButton(it) {
  if (!it.engine_dir || !it.installed || it.engine_active) return "";
  const dis = COMP.busy ? " disabled" : "";
  return `<button type="button" class="btn small ghost" data-switch="${esc(it.id)}"${dis}>Переключить движок</button>`;
}

function compDeleteButton(it) {
  if (!it.engine_dir) return "";
  if (it.engine_active) {
    return `<span class="badge" title="движок, которым Slate запустит текущую модель">активный движок</span>`;
  }
  if (!it.installed || !it.deletable) return "";
  const dis = COMP.busy ? " disabled" : "";
  return `<button type="button" class="btn small ghost" data-delete="${esc(it.id)}"${dis}>Удалить движок</button>`;
}

function renderComponents() {
  const box = $("#components-list");
  if (!COMP.items.length) {
    box.innerHTML = `<p class="note">Проверяем компоненты…</p>`;
    return;
  }
  box.innerHTML = COMP.items.map(it => {
    const ver = it.installed
      ? `<span class="badge ok">установлено</span> <b style="font-family:var(--font-mono);font-size:12.5px">${esc(it.installed_version || "—")}</b>`
      : `<span class="badge">не установлено</span>`;
    const pin = it.pinned_version
      ? `<span class="badge"><span>пин</span>&nbsp;<b style="font-weight:600">${esc(it.pinned_version)}</b></span>` : "";
    const desc = [it.desc].concat(it.notes || []).filter(Boolean).join(" · ");
    const dis = COMP.busy ? " disabled" : "";
    const su = it.self_update || {};
    const warn = (it.id === "slate" && (su.warning || su.error))
      ? `<div class="note" style="margin-top:3px;color:var(--err)">${esc(su.warning || su.error)}</div>` : "";
    return `<div class="dl-row" data-comp="${esc(it.id)}">
      <div style="min-width:0">
        <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
          <b>${esc(it.title)}</b>${ver}${compBadge(it)}${compLatestBadge(it)}${pin}
        </div>
        <div class="note" style="margin-top:3px">${esc(desc)}</div>
        <div class="note" id="comp-job-${esc(it.id)}" style="margin-top:6px" hidden></div>
        ${warn}
      </div>
      <div style="display:flex;gap:8px;align-items:flex-start;flex-wrap:wrap;justify-content:flex-end">
        ${compInstallButton(it)}
        ${compSwitchButton(it)}
        ${compDeleteButton(it)}
        <button type="button" class="btn small ghost" data-check="${esc(it.id)}"${dis}>Проверить обновление</button>
      </div>
    </div>`;
  }).join("");
}

function compJobLine(id, job) {
  const el = document.getElementById("comp-job-" + id);
  if (!el) return;
  const pct = Math.max(0, Math.min(100, Number(job.progress) || 0));
  const bad = job.status === "failed";
  const text = (job.message || "") + (job.error ? " — " + job.error : "");
  el.hidden = false;
  el.innerHTML = `<span class="bar4" style="display:block;margin-bottom:5px"><i style="width:${pct}%"></i></span>`
    + `<span style="color:${bad ? "var(--err)" : "var(--fg-3)"}">${esc(text)}</span>`;
}

function compSetBusy(on) {
  COMP.busy = !!on;
  document.querySelectorAll("#components-list [data-install], #components-list [data-check], "
    + "#components-list [data-delete], #components-list [data-switch], "
    + "#components-list [data-slate-update], #components-list [data-slate-rollback], "
    + "#components-list [data-slate-restart]").forEach(b => {
    if (COMP.busy) b.disabled = true;
  });
}

async function compPoll(jobId, compId) {
  const run = ++COMP.run;
  compSetBusy(true);
  let finalJob = null;
  try {
    for (;;) {
      const job = await apiJson("api/components/jobs/" + encodeURIComponent(jobId));
      if (run !== COMP.run) return;
      compJobLine(compId || job.component || "", job);
      if (job.status === "restarting" || job.status === "done" || job.status === "failed") {
        finalJob = job;
        break;
      }
      await new Promise(r => setTimeout(r, 700));
    }
  } catch (e) {
    if (run === COMP.run) foot("Задача компонента: " + e.message, false);
  }
  if (run !== COMP.run) return;
  if (finalJob && finalJob.status === "restarting") {
    await compWaitRestart(finalJob.message);
    return;
  }
  COMP.busy = false;
  await loadComponents();
  if (finalJob && finalJob.status === "failed") compJobLine(compId || finalJob.component || "", finalJob);
}

async function compWaitRestart(message, compId) {
  const text = message || "перезапуск… панель вернётся через несколько секунд";
  const el = document.getElementById("comp-job-" + (compId || "slate"));
  if (el) {
    el.hidden = false;
    el.innerHTML = `<span class="bar4" style="display:block;margin-bottom:5px"><i style="width:100%"></i></span>`
      + `<span style="color:var(--fg-3)">${esc(text)}</span>`;
  }
  foot(text, true);
  const started = Date.now();
  while (Date.now() - started < 90000) {
    await new Promise(r => setTimeout(r, 1200));
    try {
      const d = await apiJson("api/components");
      COMP.items = d.components || [];
      COMP.busy = !!d.busy;
      renderComponents();
      foot("панель снова на связи", true);
      return true;
    } catch (e) { /* панель ещё перезапускается */ }
  }
  foot("панель не вернулась за 90 секунд — проверьте logs/update.log", false);
  return false;
}

async function loadComponents() {
  try {
    const d = await apiJson("api/components");
    COMP.items = d.components || [];
    COMP.busy = !!d.busy;
    renderComponents();
    compFocusEngine();
    if (d.busy && d.job && d.job.id) compPoll(d.job.id, d.job.component);
  } catch (e) {
    $("#components-list").innerHTML = `<p class="note" style="color:var(--err)">Не удалось получить компоненты: ${esc(e.message)}</p>`;
  }
}

/* ?engine=<id>: пришли из подсказки «движок не читает квант модели» — подсвечиваем
   карточку нужного движка и прокручиваем к ней страницу компонентов. */
function compFocusEngine() {
  const id = new URLSearchParams(location.search).get("engine");
  if (!id || COMP.focus === id) return;
  const row = document.querySelector(`#components-list [data-comp="${CSS.escape(id)}"]`);
  if (!row) return;
  COMP.focus = id;
  row.style.outline = "2px solid var(--accent)";
  row.style.outlineOffset = "3px";
  row.scrollIntoView({ block: "center", behavior: "smooth" });
}

async function compCheck(id) {
  compSetBusy(true);
  try {
    const res = await apiJson("api/components/check", postJson({ id }));
    await compPoll(res.job, id);
  } catch (e) {
    foot("Проверка обновлений: " + e.message, false);
    COMP.busy = false;
    renderComponents();
  }
}

function compConfirmHtml(it, target) {
  const head = `<div><span>Установка/обновление</span>: <b>${esc(it.title)}</b></div>`;
  const latestNote = target === "latest"
    ? "GitHub может не отдать digest ассета: тогда целостность latest-сборки не проверяется (будет предупреждение в задаче)."
    : "Пин-сборка сверяется по SHA256 из installer/pins.json.";
  let lines = [];
  if (it.id === "llama") lines = ["Движок будет остановлен, bin/ сохранится в bin.backup-<ts>.", latestNote];
  else if (it.id === "strata") lines = ["Strata будет остановлена, tools/strata сохранится в backup.", latestNote];
  else if (it.id === "python") lines = ["Python будет заменён; если он используется Slate, обновление применится при перезапуске панели.", latestNote];
  else if (it.id === "packages") lines = ["Пакеты будут установлены через pip. Трей перезапустится."];
  else if (it.id === "cuda") lines = [
    "Движок будет остановлен: DLL CUDA заняты работающим llama-server.",
    "Прежние cudart/cublas DLL сохранятся в bin.backup-<ts>.",
    "После установки движок не запустится сам: загрузите модель, чтобы поднять llama.cpp.",
    latestNote];
  return head + lines.map(x => `<div style="margin-top:4px">${esc(x)}</div>`).join("");
}

function compSlateConfirmHtml(it) {
  const su = it.self_update || {};
  const lines = ["Панель перезапустится; движок и модель не трогаются.",
                 "Обновление Slate не останавливает движок: модель продолжает работать."];
  if (su.mode === "git") {
    lines.push("git fetch и fast-forward ветки " + (su.branch || "текущей")
      + " до origin/" + (su.branch || "…") + ".");
    if (su.dirty) lines.push("Внимание: есть незакоммиченные изменения — обновление будет отклонено.");
  } else {
    lines.push("Файлы кода обновятся из архива релиза; настройки, состояние и логи сохранятся.");
  }
  lines.push("Предыдущая версия сохранится для отката.");
  return `<div><span>Самообновление</span>: <b>${esc(it.title)}</b></div>`
    + lines.map(x => `<div style="margin-top:4px">${esc(x)}</div>`).join("");
}

function compRollbackConfirmHtml(it) {
  const lines = [
    "Панель вернётся к " + (it.rollback_label || "предыдущей версии") + ".",
    "Настройки, модели и движок не затрагиваются; панель перезапустится.",
    "Для git-установки рабочие файлы должны быть без незакоммиченных изменений.",
  ];
  return `<div><span>Откат</span>: <b>${esc(it.title)}</b></div>`
    + lines.map(x => `<div style="margin-top:4px">${esc(x)}</div>`).join("");
}

function compPythonConfirmHtml() {
  const lines = [
    "Подготовленный Python (runtime/python.new) станет основным.",
    "Прежний Python сохранится в runtime/python.backup-<ts>.",
    "Панель перезапустится; движок и модель не трогаются.",
  ];
  return `<div><span>Применение</span>: <b>Python</b></div>`
    + lines.map(x => `<div style="margin-top:4px">${esc(x)}</div>`).join("");
}

function compSwitchConfirmHtml(it) {
  const lines = [
    "Движок сервера станет: " + (it.engine_exe || it.title) + ".",
    "Модель и текущий сервер не перезапускаются: новый движок применится при следующей загрузке модели.",
    "Активный движок удалить нельзя.",
  ];
  return `<div><span>Переключение движка</span>: <b>${esc(it.title)}</b></div>`
    + lines.map(x => `<div style="margin-top:4px">${esc(x)}</div>`).join("");
}

function compDeleteConfirmHtml(it) {
  const dir = it.engine_dir || "";
  const lines = [
    "Каталог движка будет удалён: " + dir + ".",
    "Модели, настройки и общие CUDA DLL (cudart/cublas в bin/) не затрагиваются.",
    it.engine_serve_slot
      ? "Рабочий слот bin/ удалить нельзя."
      : "Движок можно поставить заново со страницы компонентов.",
  ];
  return `<div><span>Удаление движка</span>: <b>${esc(it.title)}</b></div>`
    + lines.map(x => `<div style="margin-top:4px">${esc(x)}</div>`).join("");
}

function compOpenDialog(id, target, action) {
  const it = COMP.items.find(x => x.id === id);
  if (!it) return;
  const act = action || "install";
  COMP.pending = { id, target: target === "latest" ? "latest" : "pinned", action: act };
  const title = $("#comp-dlg-title"), msg = $("#comp-dlg-msg"), yes = $("#comp-dlg-yes");
  if (act === "rollback") {
    title.textContent = "Откат Slate";
    msg.innerHTML = compRollbackConfirmHtml(it);
    yes.textContent = "Откатить";
  } else if (act === "delete") {
    title.textContent = "Удаление движка";
    msg.innerHTML = compDeleteConfirmHtml(it);
    yes.textContent = "Удалить движок";
  } else if (act === "switch") {
    title.textContent = "Переключение движка";
    msg.innerHTML = compSwitchConfirmHtml(it);
    yes.textContent = "Переключить";
  } else if (act === "slate-update") {
    title.textContent = "Самообновление Slate";
    msg.innerHTML = compSlateConfirmHtml(it);
    yes.textContent = "Обновить и перезапустить";
  } else if (act === "restart-python") {
    title.textContent = "Применение Python";
    msg.innerHTML = compPythonConfirmHtml();
    yes.textContent = "Применить и перезапустить";
  } else {
    title.textContent = "Установка компонента";
    msg.innerHTML = compConfirmHtml(it, COMP.pending.target);
    yes.textContent = COMP.pending.target === "latest" ? "Обновить компонент" : "Установить";
  }
  $("#comp-dlg-status").textContent = "";
  $("#comp-dlg").showModal();
}

$("#components-list").addEventListener("click", e => {
  const chk = e.target.closest("[data-check]");
  if (chk) { compCheck(chk.dataset.check); return; }
  const su = e.target.closest("[data-slate-update]");
  if (su) { if (!su.disabled) compOpenDialog("slate", "latest", "slate-update"); return; }
  const rb = e.target.closest("[data-slate-rollback]");
  if (rb) { if (!rb.disabled) compOpenDialog("slate", "latest", "rollback"); return; }
  const rs = e.target.closest("[data-slate-restart]");
  if (rs) { if (!rs.disabled) compOpenDialog("python", "latest", "restart-python"); return; }
  const ins = e.target.closest("[data-install]");
  if (!ins || ins.disabled) return;
  compOpenDialog(ins.dataset.install, ins.dataset.target);
});

$("#components-list").addEventListener("click", e => {
  const del = e.target.closest("[data-delete]");
  if (!del || del.disabled) return;
  compOpenDialog(del.dataset.delete, "pinned", "delete");
});

$("#components-list").addEventListener("click", e => {
  const sw = e.target.closest("[data-switch]");
  if (!sw || sw.disabled) return;
  compOpenDialog(sw.dataset.switch, "pinned", "switch");
});

$("#comp-dlg-yes").onclick = async () => {
  if (!COMP.pending) return;
  const yes = $("#comp-dlg-yes");
  const { id, target, action } = COMP.pending;
  const act = action || "install";
  try {
    yes.disabled = true;
    if (act === "slate-update") {
      $("#comp-dlg-status").textContent = "Обновляем и перезапускаем…";
      const res = await apiJson("api/components/install", postJson({ id: "slate", target: "latest", confirm: true }));
      $("#comp-dlg").close();
      if (res.restarting) {
        await compWaitRestart(res.message);
      } else {
        foot(res.message || "обновлений нет", true);
        COMP.busy = false;
        await loadComponents();
      }
      return;
    }
    if (act === "rollback") {
      $("#comp-dlg-status").textContent = "Откатываем…";
      const res = await apiJson("api/components/slate/rollback", postJson({ confirm: true }));
      $("#comp-dlg").close();
      await compWaitRestart(res.message || "откат выполнен; панель перезапускается");
      return;
    }
    if (act === "restart-python") {
      $("#comp-dlg-status").textContent = "Перезапускаем панель…";
      const res = await apiJson("api/components/slate/restart", postJson({ mode: "python", confirm: true }));
      $("#comp-dlg").close();
      await compWaitRestart(res.message, "python");
      return;
    }
    if (act === "delete") {
      $("#comp-dlg-status").textContent = "Удаляем движок…";
      const res = await apiJson("api/components/delete", postJson({ id, confirm: true }));
      $("#comp-dlg").close();
      foot(`Движок удалён: ${res.title || id} (${res.deleted || ""})`, true);
      COMP.busy = false;
      await loadComponents();
      return;
    }
    if (act === "switch") {
      $("#comp-dlg-status").textContent = "Переключаем движок…";
      const res = await apiJson("api/components/switch", postJson({ id, confirm: true }));
      $("#comp-dlg").close();
      foot(res.message || "движок переключён", true);
      COMP.busy = false;
      await loadComponents();
      return;
    }
    $("#comp-dlg-status").textContent = "Запускаем установку…";
    const res = await apiJson("api/components/install", postJson({ id, target, confirm: true }));
    $("#comp-dlg").close();
    await compPoll(res.job, id);
  } catch (e) {
    $("#comp-dlg-status").textContent = "Ошибка: " + e.message;
  } finally {
    yes.disabled = false;
  }
};
$("#comp-dlg-no").onclick = () => $("#comp-dlg").close();
$("#comp-dlg").onclick = e => { if (e.target === e.currentTarget) e.currentTarget.close(); };

$("#host").textContent = location.host;

loadProfile().then(loadLocalPicks);
loadComponents();


