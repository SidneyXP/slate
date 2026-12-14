"use strict";
/* models.js - страница Models: локальный скан + каталог Hugging Face (GGUF)
   + серверные загрузки. «В настройки» кладёт slate.modelPath / slate.hfRepo
   в sessionStorage; страница Settings подхватывает при загрузке. */

const $ = s => document.querySelector(s);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmtN = n => Number(n || 0).toLocaleString("en-US");
const gb = n => !n ? "—" : (n / 1024 ** 3 >= 10 ? (n / 1024 ** 3).toFixed(1) : (n / 1024 ** 3).toFixed(2)) + " ГиБ";
const num = n => typeof n === "number" && Number.isFinite(n);
const day = iso => iso ? String(iso).slice(0, 10) : "—";

let machine = null, localModels = [], activePath = "";
let remoteCursor = "", remoteItems = [], detailCache = new Map(), openRepo = "";
let dlTimer = null;
let dlJobs = [];
/* id ошибок, которые пользователь уже подтвердил кнопкой «Скрыть»: живут до перезагрузки
   страницы. Активные задачи сюда не попадают, done/cancelled в карточку не рендерятся. */
const dismissedJobs = new Set();

async function apiJson(url, opts) {
  const r = await fetch(url, Object.assign({ cache: "no-store" }, opts || {}));
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error((d.error && d.error.message) || ("HTTP " + r.status));
  return d;
}

/* ---- общий диалог подтверждения ---- */
let confirmResolve = null;
function openConfirm(title, text, yesLabel) {
  $("#confirm-title").textContent = title;
  $("#confirm-text").textContent = text;
  $("#confirm-yes").textContent = yesLabel || "Подтвердить";
  $("#confirm-msg").textContent = "";
  const d = $("#confirm");
  d.showModal();
  return new Promise(res => { confirmResolve = res; });
}
$("#confirm-form").addEventListener("submit", e => {
  e.preventDefault();
  $("#confirm").close();
  confirmResolve && confirmResolve(true);
  confirmResolve = null;
});
$("#confirm-no").onclick = () => { $("#confirm").close(); confirmResolve && confirmResolve(false); confirmResolve = null; };
$("#confirm").onclick = e => { if (e.target === e.currentTarget) { e.currentTarget.close(); confirmResolve && confirmResolve(false); confirmResolve = null; } };

/* ---- вкладки: на странице остались только локальные модели, переключателя нет;
   обработчик оставлен на случай, если вкладку вернут ---- */
const tabsSeg = document.querySelector(".tabs-seg");
if (tabsSeg) tabsSeg.addEventListener("click", e => {
  const b = e.target.closest("button[data-tab]"); if (!b) return;
  document.querySelectorAll(".tabs-seg button").forEach(x => x.setAttribute("aria-selected", String(x === b)));
  $("#pane-local").hidden = b.dataset.tab !== "local";
  const remote = $("#pane-remote");
  if (remote) remote.hidden = b.dataset.tab !== "remote";
  if (b.dataset.tab === "remote" && !remoteItems.length) searchRemote(false);
});
function showTab(name) { document.querySelector(`button[data-tab="${name}"]`)?.click(); }

/* ---- локальные модели ---- */
async function loadLocal() {
  try {
    const d = await apiJson("api/catalog/local");
    machine = d.machine;
    activePath = d.active_path || "";
    localModels = d.models || [];
    const lc = $("#local-count"); if (lc) lc.textContent = localModels.length ? `(${localModels.length})` : "";
    $("#machine-line").textContent = machine
      ? `${machine.gpu_name || "GPU"} · VRAM ${gb(machine.vram_bytes)} · RAM ${gb(machine.ram_bytes)} · свободно на диске ${gb(machine.disk && machine.disk.free)}`
      : "";
    renderLocal();
  } catch (e) {
    $("#local-list").innerHTML = `<div class="note" style="color:var(--err)">Не удалось просканировать модели: ${esc(e.message)}</div>`;
  }
}

const baseName = p => String(p || "").replace(/\\/g, "/").split("/").pop().toLowerCase();
const isActiveJob = j => j.status === "running" || j.status === "queued";
function jobBadge(j) {
  return isActiveJob(j) ? `<span class="badge accent">${j.status === "running" ? "скачивается" : "в очереди"}</span>` : "";
}
function jobProgress(j) {
  const pct = j.percent == null ? 0 : Math.min(100, j.percent);
  return `<span class="bar4"><i style="width:${pct}%"></i></span><span class="mmeta">${j.total ? `${gb(j.done)} из ${gb(j.total)} (${j.percent == null ? 0 : j.percent}%)` : gb(j.done)}${j.error ? " · " + esc(j.error) : ""}</span>`;
}
function jobForModel(m) {
  const names = new Set(m.files.map(f => baseName(f.name)));
  return dlJobs.find(j => isActiveJob(j) && (j.files || []).some(f => names.has(baseName(f))));
}
function seriesLabel(file) {
  return String(file || "").split(/[\\/]/).pop()
    .replace(/-\d{5}-of-\d{5}\.gguf$/i, ".gguf").replace(/\.gguf$/i, "");
}

/* ---- движки моделей: бейджи на карточках, квантах и в локальном списке ----
   llama.cpp - нейтральный, Strata - свой оттенок, компаньон (mmproj/PLE/vocab)
   - приглушённый пунктирный: это не самостоятельная модель. */
const ENGINE_TITLE = {
  "llama.cpp": "Запускается движком llama.cpp",
  strata: "Запускается движком Strata",
  aux: "Вспомогательный файл или репозиторий без самостоятельной модели",
};
function engineBadge(kind, title) {
  if (!kind) return "";
  const cls = kind === "llama.cpp" ? "engine-llama" : kind === "strata" ? "engine-strata" : "engine-aux";
  const label = kind === "aux" ? "компаньон" : kind === "strata" ? "Strata" : "llama.cpp";
  return `<span class="badge ${cls}" title="${esc(title || ENGINE_TITLE[kind] || "")}">${label}</span>`;
}
function groupEngineKind(g) {
  if (!g) return "";
  if (g.aux) return "aux";
  const series = String(g.series || "").toLowerCase();
  if (g.engine === "strata" || g.kind === "strata" || series.endsWith(".strata")) return "strata";
  if (g.engine === "llama.cpp" || g.kind === "llama.cpp" || series.endsWith(".gguf")) return "llama.cpp";
  return "llama.cpp";                  // группы каталога — только GGUF-кванты и Strata-паки
}
function localEngineKind(m) {
  const names = [m.series, m.first_path].concat((m.files || []).map(f => f.name || f.path || ""));
  if (names.some(n => /\.strata$/i.test(String(n || "")))) return "strata";
  if (m.aux) return "aux";
  if (m.engine === "strata") return "strata";
  if (m.engine === "llama.cpp") return "llama.cpp";
  return m.runnable === false ? "aux" : "llama.cpp";
}
function repoEngineKinds(m, d) {
  let kinds = [];
  if (d) {
    kinds = (d.engines || []).slice();
    if (!kinds.length) (d.groups || []).forEach(g => { const k = groupEngineKind(g); if (k) kinds.push(k); });
  } else {
    kinds = (m.engines || []).slice();
    if (!kinds.length) {
      if (m.gguf_packs || m.downloadable_kind === "llama.cpp") kinds.push("llama.cpp");
      if (m.strata_packs || m.downloadable_kind === "strata") kinds.push("strata");
    }
  }
  const order = ["llama.cpp", "strata", "aux"];
  kinds = kinds.filter((k, i) => k && kinds.indexOf(k) === i).sort((a, b) => order.indexOf(a) - order.indexOf(b));
  return kinds.length ? kinds : ["aux"];
}

function renderLocal() {
  const q = ($("#local-q").value || "").toLowerCase();
  const rows = localModels.filter(m =>
    !q || (m.series + " " + m.dir + " " + (m.quant || "") + " " + ((m.header && m.header.name) || "")).toLowerCase().includes(q));
  const matched = new Set();
  const localHtml = rows.map(m => {
    const h = m.header || {};
    const shardNote = m.shards > 1 ? ` · ${m.shards} шарда` : "";
    const job = jobForModel(m);
    const draft = !!m.draft || !!m.aux || /dflash|-mtp|mtp[-_.]|eagle|draft|vocab|mmproj|refusal/i.test(m.series + " " + (m.first_path || ""));
    if (job) matched.add(job.id);
    return `<div class="mrow">
      <div>
        <div class="mid">${esc(m.series)} <span class="ebadges">${engineBadge(localEngineKind(m))}${m.active ? `<span class="badge accent">активна сейчас</span>` : ""}${draft && !m.aux ? `<span class="badge warn">draft — не основная модель</span>` : ""}${job ? jobBadge(job) : ""}</span></div>
        <div class="mmeta">
          <span>${esc(m.dir)}</span>
          ${m.quant ? `<span>квант ${esc(m.quant)}</span>` : ""}
          <span>${gb(m.total_size)}${shardNote}</span>
          ${h.arch ? `<span>${esc(h.arch)} · слоёв ${h.n_layer || "—"}</span>` : ""}
          ${h.expert_count ? `<span>экспертов/слой ${h.expert_count}</span>` : ""}
        </div>
        ${job ? `<div class="mmeta">${jobProgress(job)}</div>` : ""}
      </div>
      <div class="mactions">
        <button type="button" class="btn small" data-use="${esc(m.first_path)}" ${job || draft || m.runnable === false ? `disabled title="${m.runnable === false ? esc(m.reason || "Модель не запускается llama.cpp") : draft ? "Draft-модель: не основная, в настройки как основная не ставится" : "Модель ещё скачивается"}"` : ""}>В настройки</button>
        <button type="button" class="btn small ghost" data-copy="${esc(m.first_path)}">Путь</button>
        <button type="button" class="btn small danger" data-del="${esc(m.series)}" ${m.active || job ? `disabled title="${m.active ? "Активная модель" : "Модель ещё скачивается"}"` : ""}>Удалить</button>
      </div>
    </div>`;
  }).join("");
  /* скачивающиеся модели, которых ещё нет среди локальных файлов */
  const synthHtml = dlJobs.filter(j => isActiveJob(j) && !matched.has(j.id)
    && (!q || (j.repo + " " + j.dest_dir + " " + (j.files || []).join(" ")).toLowerCase().includes(q)))
    .map(j => `<div class="mrow">
      <div>
        <div class="mid">${esc(seriesLabel(j.files && j.files[0]))} ${jobBadge(j)}</div>
        <div class="mmeta">
          <span>${esc(j.dest_dir)}</span>
          <span>репозиторий ${esc(j.repo)}</span>
          <span>${(j.files || []).length > 1 ? (j.files || []).length + " шарда" : ""}</span>
        </div>
        <div class="mmeta">${jobProgress(j)}${j.current ? `<span>файл ${esc(j.current)}</span>` : ""}</div>
      </div>
      <div class="mactions">
        <button type="button" class="btn small danger" data-cancel="${esc(j.id)}">Отменить</button>
      </div>
    </div>`).join("");
  $("#local-list").innerHTML = (synthHtml + localHtml) || `<p class="note">Моделей не найдено — скачайте из каталога Hugging Face или положите GGUF в папку моделей.</p>`;
}

$("#local-q").addEventListener("input", renderLocal);
$("#local-list").addEventListener("click", async e => {
  const cancel = e.target.closest("[data-cancel]");
  if (cancel) {
    try {
      await apiJson("api/catalog/download/cancel", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id: cancel.dataset.cancel }) });
      pollDownloads();
    } catch (_) {}
    return;
  }
  const use = e.target.closest("[data-use]");
  const cp = e.target.closest("[data-copy]");
  const del = e.target.closest("[data-del]");
  if (use) {
    try { sessionStorage.setItem("slate.modelPath", use.dataset.use); sessionStorage.removeItem("slate.hfRepo"); } catch (_) {}
    location.href = "settings";
    return;
  }
  if (cp) {
    try { await navigator.clipboard.writeText(cp.dataset.copy); cp.textContent = "Скопировано"; }
    catch (_) { cp.textContent = cp.dataset.copy; }
    setTimeout(() => { cp.textContent = "Путь"; }, 1500);
    return;
  }
  if (del) {
    const m = localModels.find(x => x.series === del.dataset.del);
    if (!m) return;
    const paths = m.files.map(f => f.path);
    const ok = await openConfirm("Удалить модель?",
      `${m.series} — ${m.files.length} файл(ов), ${gb(m.total_size)}. Действие необратимо.`, "Удалить");
    if (!ok) return;
    try {
      const d = await apiJson("api/catalog/delete-local", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ paths, confirm: true }) });
      await loadLocal();
      $("#foot").textContent = `Удалено файлов: ${d.deleted.length}, освобождено ${gb(d.freed_bytes)}`;
    } catch (err) {
      $("#foot").textContent = "Ошибка удаления: " + err.message;
    }
  }
});

/* ---- удалённый каталог Hugging Face ---- */
function remoteParams(cursor) {
  const p = new URLSearchParams({
    q: $("#q").value.trim(), sort: $("#sort").value, pipeline: $("#pipeline").value,
    gguf: $("#gguf-only").checked ? "1" : "0", limit: "24",
  });
  if (cursor) p.set("cursor", cursor);
  return p;
}

async function searchRemote(append) {
  const status = $("#remote-status");
  $("#more").hidden = true;
  status.textContent = append ? "Загружаем ещё…" : "Спрашиваем Hugging Face…";
  try {
    const d = await apiJson("api/catalog/search?" + remoteParams(append ? remoteCursor : "").toString());
    remoteItems = append ? remoteItems.concat(d.items || []) : (d.items || []);
    remoteCursor = d.next_cursor || "";
    status.textContent = remoteItems.length
      ? `Найдено в выдаче: ${remoteItems.length} репозиториев${$("#gguf-only").checked ? " (только GGUF)" : ""}. Раскройте карточку, чтобы увидеть файлы и размеры квантов.`
      : "Ничего не нашлось. Попробуйте другой запрос или отключите «Только GGUF».";
    $("#more").hidden = !remoteCursor;
    renderRemote();
  } catch (e) {
    status.innerHTML = `<span style="color:var(--err)">Каталог недоступен: ${esc(e.message)}. Проверьте сеть — локальная вкладка работает офлайн.</span>`;
  }
}

function fitBadge(fit) {
  if (!fit) return "";
  const cls = fit[2] === "ok" ? "ok" : fit[2] === "warn" ? "warn" : "err";
  return `<span class="badge ${cls}" title="${esc(fit[1])}">${esc(fit[1])}</span>`;
}

function renderRemote() {
  $("#remote-list").innerHTML = remoteItems.map(m => {
    const open = openRepo === m.id;
    const d = detailCache.get(m.id);
    let detailHtml = "";
    if (open && d) {
      const groups = (d.groups || []).map(g => {
        const isDraft = /-mtp(\.|_)|eagle/i.test(g.series);
        const isStrata = g.engine === "strata" || g.kind === "strata" || String(g.series || "").toLowerCase().endsWith(".strata");
        const hfCmd = isStrata
          ? String(g.files?.[0]?.name || g.series || "")
          : (isDraft
            ? `--hf-file ${g.files[0] ? g.files[0].name : ""}`
            : `--hf-repo ${g.quant ? `${m.id}:${g.quant}` : m.id}`);
        const kindBadge = engineBadge(groupEngineKind(g));
        return `<div class="qrow">
          <span class="qname">${esc(g.series)} <span class="dim">· ${g.files.length > 1 ? g.files.length + " шард" : "1 файл"}</span>
            <span class="ebadges">${kindBadge}</span></span>
          <span class="qsize">${gb(g.total_size)}</span>
          ${fitBadge(g.fit)}
          <span style="display:flex;gap:6px">
            <button type="button" class="btn small" data-dl="${esc(m.id)}" data-series="${esc(g.series)}">Скачать</button>
            ${isStrata
              ? ""
              : `<button type="button" class="btn small ghost" data-hf="${esc(hfCmd)}" title="Команда в батник: ${esc(hfCmd)}">${isDraft ? "--hf-file" : "--hf-repo"}</button>`}
          </span>
        </div>`;
      }).join("");
      const companions = (d.companions || []).map(f => `<div class="qrow qrow-aux">
          <span class="qname">${esc(f.name)} <span class="ebadges">${engineBadge("aux")}</span></span>
          <span class="qsize">${gb(f.size)}</span>
        </div>`).join("");
      detailHtml = `<div class="mdetail">
        <div class="mmeta" style="margin-bottom:8px">
          ${d.arch ? `<span>архитектура ${esc(d.arch)}</span>` : ""}
          ${d.context_length ? `<span>контекст ${fmtN(d.context_length)}</span>` : ""}
          ${d.license ? `<span>лицензия ${esc(d.license)}</span>` : ""}
          ${d.gated ? `<span class="badge warn">доступ по токену HF</span>` : ""}
          <a href="${esc(d.url)}" target="_blank" rel="noopener">страница на Hugging Face</a>
        </div>
        ${groups || `<p class="note">GGUF-файлов не найдено в репозитории.</p>`}
        ${companions}
        ${d.runnable === false ? `<p class="note" style="margin-top:8px;color:var(--warn)">${esc(d.reason || "Этот репозиторий нельзя запустить в llama.cpp.")}</p>` : ""}
        ${(d.mmproj_files || []).length ? `<p class="note" style="margin-top:8px">mmproj: ${d.mmproj_files.map(f => `${esc(f.name)} (${gb(f.size)})`).join(", ")} — скачивается сам при --hf-repo или вместе с моделью при загрузке первого шарда vision-модели (здесь отдельно не качается).</p>` : ""}
      </div>`;
    } else if (open) {
      detailHtml = `<div class="mdetail"><p class="note">Загружаем файлы и размеры…</p></div>`;
    }
    return `<div class="mrow">
      <div>
        <div class="mid">${esc(m.id)} <span class="ebadges">${repoEngineKinds(m, d).map(k => engineBadge(k)).join("")}${m.gated ? `<span class="badge warn">требует токен HF</span>` : ""}</span></div>
        <div class="mmeta">
          <span>↓ ${fmtN(m.downloads)} · ♥ ${fmtN(m.likes)}</span>
          ${m.pipeline ? `<span>${esc(m.pipeline)}</span>` : ""}
          ${m.license ? `<span>${esc(m.license)}</span>` : ""}
          <span>обновлено ${day(m.last_modified)}</span>
        </div>
      </div>
      <div class="mactions">
        <button type="button" class="btn small ghost" data-open="${esc(m.id)}">${open ? "Свернуть" : "Файлы и кванты"}</button>
        <button type="button" class="btn small" data-usehf="${esc(m.id)}" ${(d && d.runnable === false) || (!d && m.downloadable_kind === "strata") ? `disabled title="${esc((d && d.reason) || (m.downloadable_kind === "strata" ? "Strata-пакет: скачивание доступно, но в llama.cpp не запускается" : "Не запускается в llama.cpp"))}"` : `title="Поставить --hf-repo в настройки"`}>В настройки</button>
      </div>
      ${detailHtml}
    </div>`;
  }).join("");
}

async function toggleDetail(repo) {
  openRepo = openRepo === repo ? "" : repo;
  renderRemote();
  if (!openRepo || detailCache.has(repo)) return;
  try {
    const d = await apiJson("api/catalog/model?repo=" + encodeURIComponent(repo));
    detailCache.set(repo, d);
  } catch (e) {
    $("#remote-status").innerHTML = `<span style="color:var(--err)">Не удалось получить детали ${esc(repo)}: ${esc(e.message)}</span>`;
  }
  renderRemote();
}
const remoteList = document.getElementById("remote-list");
if (remoteList) remoteList.addEventListener("click", async e => {
  const open = e.target.closest("[data-open]");
  const usehf = e.target.closest("[data-usehf]");
  const hf = e.target.closest("[data-hf]");
  const dl = e.target.closest("[data-dl]");
  if (open) { toggleDetail(open.dataset.open); return; }
  if (usehf) {
    try { sessionStorage.setItem("slate.hfRepo", usehf.dataset.usehf); sessionStorage.removeItem("slate.modelPath"); } catch (_) {}
    location.href = "settings";
    return;
  }
  if (hf) {
    const label = hf.textContent;
    try { await navigator.clipboard.writeText(hf.dataset.hf); hf.textContent = "Скопировано"; }
    catch (_) { hf.textContent = hf.dataset.hf; }
    setTimeout(() => { hf.textContent = label; }, 1500);
    return;
  }
  if (dl) {
    const repo = dl.dataset.dl, series = dl.dataset.series;
    const d = detailCache.get(repo);
    const g = d && (d.groups || []).find(x => x.series === series);
    if (!g) return;
    const ok = await openConfirm("Скачать квант?",
      `${series} — ${g.files.length} файл(ов), суммарно ${gb(g.total_size)}. Куда: models (подпапка репозитория). На машине свободно: ${gb(machine && machine.disk && machine.disk.free)}.`, "Скачать");
    if (!ok) return;
    try {
      await apiJson("api/catalog/download", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ repo, files: g.files }) });
      showTab("local");
      pollDownloads();
    } catch (err) {
      $("#foot").textContent = "Ошибка загрузки: " + err.message;
    }
  }
});

let remoteTimer = null;
const debounceSearch = () => { clearTimeout(remoteTimer); remoteTimer = setTimeout(() => searchRemote(false), 420); };
if (document.getElementById("q")) {
  $("#q").addEventListener("input", debounceSearch);
  $("#sort").addEventListener("change", () => searchRemote(false));
  $("#pipeline").addEventListener("change", () => searchRemote(false));
  $("#gguf-only").addEventListener("change", () => searchRemote(false));
  $("#more").onclick = () => searchRemote(true);
}

/* ---- загрузки: опрос и рендер ----
   Карточка показывает только то, что требует действия: активные задачи и ошибки,
   которые пользователь ещё не скрыл. done/cancelled не рендерятся вообще:
   завершённая модель появляется в локальном списке (loadLocal), а отменённая
   просто исчезает - это и есть подтверждение отмены. */
function renderDownloads() {
  const jobs = dlJobs.filter(j => isActiveJob(j)
    || (j.status === "error" && !dismissedJobs.has(j.id)));
  $("#dl-card").hidden = !jobs.length;
  $("#dl-list").innerHTML = jobs.map(j => {
    const st = j.status === "error" ? `<span class="badge err">ошибка</span>`
      : `<span class="badge accent">${j.status === "running" ? "скачивается" : "в очереди"}</span>`;
    return `<div class="dl-row">
      <span style="font-family:var(--font-mono);font-size:12.5px">${esc(j.repo)} · ${esc(j.files.join(", "))}</span>
      <span style="display:flex;gap:8px;align-items:center">${st}
        ${isActiveJob(j)
          ? `<button type="button" class="btn small danger" data-cancel="${esc(j.id)}">Отменить</button>`
          : `<button type="button" class="btn small ghost" data-dismiss="${esc(j.id)}">Скрыть</button>`}</span>
      <span class="bar4"><i style="width:${j.percent == null ? 0 : Math.min(100, j.percent)}%"></i></span>
      <span class="mmeta">${j.total ? `${gb(j.done)} из ${gb(j.total)} (${j.percent}%)` : gb(j.done)}${j.current ? " · " + esc(j.current) : ""}${j.error ? " · " + esc(j.error) : ""}</span>
    </div>`;
  }).join("");
}

async function pollDownloads() {
  try {
    const d = await apiJson("api/catalog/downloads");
    const jobs = d.jobs || [];
    dlJobs = jobs;
    const active = jobs.some(isActiveJob);
    renderDownloads();
    renderLocal();
    if (active) { dlTimer = setTimeout(pollDownloads, 1000); return; }
    if (dlTimer && jobs.some(j => j.status === "done")) loadLocal();
  } catch (_) { /* опрос повторится по таймеру ниже */ }
}
$("#dl-list").addEventListener("click", async e => {
  const dis = e.target.closest("[data-dismiss]");
  if (dis) { dismissedJobs.add(dis.dataset.dismiss); renderDownloads(); return; }
  const b = e.target.closest("[data-cancel]"); if (!b) return;
  try {
    await apiJson("api/catalog/download/cancel", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ id: b.dataset.cancel }) });
    pollDownloads();
  } catch (_) {}
});

$("#host").textContent = location.host;
loadLocal();
pollDownloads();


