/* slate.js - темы интерфейса Slate и доработки hero.

   Апстрим не правится: обе спокойные палитры лежат в web/slate-palette.css и
   выбираются атрибутом data-theme на <html>, а шкала цвета - подменой глобальной
   heatAt() (function heatAt в app.js объявлена на верхнем уровне классического
   скрипта, т.е. это свойство window; app.js вызывает её по имени, поэтому
   переопределение работает и правки апстрима не требует).

   aA в шапке или клавиша P крутят: calm (терракота) -> steel (сталь и песок) ->
   neon (тёмный оригинал).  Выбор в localStorage ("slate.theme").

   Плюс тут: подписи времени под hero-графиками, полоски «не в VRAM»/«шина» и строка
   «почему медленно / почему падает» под картой весов - то, чего в апстриме нет, но
   что на этом железе объясняет и 25 tok/s, и вечерние CUDA OOM.
*/
"use strict";

const THEMES = ["calm", "ember", "ice", "lime"];

/* heat-шкала: во всех темах «горячее = светлее», разная только температура верха */
const RAMPS = {
  /* терракота: тёплая, но без вспышки в белый */
  calm: [[0, [58, 68, 76]], [.30, [86, 74, 68]], [.48, [126, 96, 74]],
         [.64, [163, 120, 86]], [.82, [196, 152, 112]], [1, [219, 186, 153]]],
  /* яркий оранжевый: классическая оранжевая шкала, верх чуть мягче белого */
  ember: [[0, [42, 51, 60]], [.30, [90, 42, 30]], [.48, [184, 64, 26]],
          [.64, [242, 102, 43]], [.82, [255, 181, 71]], [1, [255, 224, 178]]],
  /* лёд: от грифельного к циану и почти белому льду */
  ice: [[0, [27, 40, 54]], [.30, [14, 79, 107]], [.48, [14, 116, 144]],
        [.64, [8, 145, 178]], [.82, [34, 211, 238]], [1, [165, 243, 252]]],
  /* лайм: от тёмно-зелёного к салатовому */
  lime: [[0, [26, 40, 34]], [.30, [54, 83, 20]], [.48, [77, 124, 15]],
         [.64, [101, 163, 13]], [.82, [163, 230, 53]], [1, [236, 252, 203]]]
};

function makeHeat(stops) {
  return function (t) {
    t = Math.min(1, Math.max(0, t));
    const i = stops.findIndex(s => s[0] >= t), b = stops[Math.max(1, i)], a = stops[Math.max(0, i - 1)];
    const f = b[0] === a[0] ? 0 : (t - a[0]) / (b[0] - a[0]);
    return "rgb(" + a[1].map((c, k) => Math.round(c + (b[1][k] - c) * f)).join(",") + ")";
  };
}

function applyTheme(name) {
  if (!THEMES.includes(name)) name = "calm";
  /* тема - только атрибут: обе спокойные палитры лежат в slate-palette.css и
     выбираются селектором html[data-theme=...]. Никаких include/exclude ссылок -
     отключённый stylesheet не грузится, и цвет приехал бы на кадр позже */
  document.documentElement.dataset.theme = name;
  window.heatAt = makeHeat(RAMPS[name]);
  const btn = document.getElementById("theme");
  if (btn) {
    btn.dataset.on = name === "calm" ? "0" : "1";
    btn.textContent = name === "ice" ? "Aa" : "aA";
    btn.title = { calm: "Палитра: терракота (12.9:1). Клик - яркий оранжевый, P",
                  ember: "Палитра: яркий оранжевый (16:1). Клик - лёд, P",
                  ice: "Палитра: лёд и небо (14.8:1). Клик - лайм, P",
                  lime: "Палитра: лайм и зелень (13.5:1). Клик - терракота, P" }[name];
  }
  try { localStorage.setItem("slate.theme", name); } catch (e) { /* приватный режим */ }
  if (typeof M !== "undefined" && M && typeof draw === "function") draw();
}

document.addEventListener("DOMContentLoaded", () => {
  let saved = "calm";
  try { saved = localStorage.getItem("slate.theme") || "calm"; } catch (e) { }
  applyTheme(saved);
  const next = () => THEMES[(THEMES.indexOf(document.documentElement.dataset.theme) + 1) % THEMES.length];
  const btn = document.getElementById("theme");
  if (btn) btn.addEventListener("click", () => applyTheme(next()));
  document.addEventListener("keydown", e => {
    /* нельзя e.target.matches(...): у document метода matches нет, и слушатель
       падал бы на первом же событии (клавиша вообще не работала). Плюс
       contenteditable и select - тоже поля, где "p" означает текст */
    const t = e.target || {};
    const tag = (t.tagName || "").toLowerCase();
    if (tag === "input" || tag === "textarea" || tag === "select" || t.isContentEditable) return;
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    if ((e.key || "").toLowerCase() === "p") { e.preventDefault(); applyTheme(next()); }
  });
  slateNav();
  axis();
  whyNot();
});

/* ---- навигация по разделам Slate (ставится в шапку на каждой странице) ---- */
function slateNav() {
  const top = document.querySelector("header.top");
  if (!top || top.querySelector(".slate-nav")) return;
  const path = location.pathname;
  const here = p => (p === "/" ? (path === "/" || path === "/index.html")
    : path === p
    || (p === "/api-monitor" && path === "/monitor")) ? ' aria-current="page"' : "";
  const nav = document.createElement("nav");
  nav.className = "slate-nav";
  nav.setAttribute("aria-label", "Разделы Slate");
  nav.innerHTML =
    `<a href="/"${here("/")}>Главная</a>`
    + `<a href="api-monitor"${here("/api-monitor")}>Запросы</a>`
    + `<a href="models"${here("/models")}>Модели</a>`
    + `<a href="api"${here("/api")}>API</a>`
    + `<a href="setup"${here("/setup")}>Установка</a>`
    + `<a href="settings"${here("/settings")}>Настройки</a>`;
  /* меню - сразу после логотипа: его ширина одинакова на всех страницах, поэтому
     и позиция одна и та же. Раньше nav вставлялся перед кнопкой темы, и на
     /api-monitor оказывался между «Clear all» и темой - отсюда разные наборы. */
  const brand = top.querySelector(".brand");
  if (brand) brand.after(nav); else top.prepend(nav);
}

/* ---- риски времени под hero-графиками ----
   app.js перетирает innerHTML контейнера при каждой перерисовке, поэтому подписи
   возвращаем по MutationObserver. Цикла нет: проверяем наличие до вставки. */
const AXIS = [["60 с", 0], ["30 с", 50], ["сейчас", 100]];

function axis() {
  const paint = () => {
    for (const id of ["dec-chart", "pre-chart"]) {
      const el = document.getElementById(id);
      if (!el || el.querySelector(".axis")) continue;
      const box = document.createElement("div");
      box.className = "axis";
      box.innerHTML = AXIS.map(([t, x]) => `<span style="left:${x}%">${t}</span>`).join("");
      el.append(box);
    }
  };
  paint();
  const ob = new MutationObserver(paint);
  for (const id of ["dec-chart", "pre-chart"]) {
    const el = document.getElementById(id);
    if (el) ob.observe(el, { childList: true });
  }
}

/* ---- «почему медленно и почему падает» под картой весов ----
   Главный ограничитель этого ноутбука - не вычислитель, а шина: сколько байт весов
   живёт вне VRAM и сколько через PCIe читается. Второй сигнал - сколько VRAM
   осталось: пока запас меньше ~0.5 ГиБ, llama.cpp при новом запросе докачивает
   веса/графы и падает с CUDA OOM посреди длинной сессии. */
function whyNot() {
  const host = document.querySelector(".col.exp");
  if (!host) return;
  let el = document.getElementById("why");
  if (!el) {
    el = document.createElement("div");
    el.id = "why";
    host.append(el);
  }
  const fmt = n => n.toLocaleString("en-US");
  const tick = () => {
    if (typeof M === "undefined" || !M) return;
    const g = ((M.hardware || {}).gpus || [])[0] || {}, eng = M.engine || {};
    const hist = ((M.history || {}).gpus || []).find(x => x.index === g.index) || {};
    const out = g.mem_total || 0, used = g.mem_used || 0, free = (out - used) / 1024 ** 3;
    /* host_weight_bytes - веса вне VRAM БЕЗ эмбеддингов: их порция читается на
       каждый токен. Эмбеддинги (11.4 ГиБ) живут в полоске «не в VRAM» - иначе две
       строки на экране спорили бы о числах 10.9 и 22.3 */
    const ram = (eng.host_weight_bytes || 0) / 1024 ** 3;
    const rx = g.pcie_rx_mb;
    /* в простое берём максимум за минуту: среднее по idle-секундам превращает 9 ГБ/с в ноль */
    const rxMax = Math.max(0, ...(hist.pcie_rx_mb || []).filter(v => typeof v === "number"));
    const live = M.live && (M.live.state === "generating" || M.live.state === "reading");
    const bits = [];
    if (ram > 0) bits.push(`на токен из RAM: ${ram.toFixed(1)} ГиБ`);
    if (typeof rx === "number" && (rx > 1 || rxMax > 1 || live)) {
      bits.push(`PCIe чтение: ${fmt(Math.round(live ? rx : Math.max(rx, rxMax)))} МБ/с`
                + (!live && rxMax > 1 ? " (макс за минуту)" : ""));
    }
    if (out) bits.push(`VRAM свободно: ${free.toFixed(2)} из ${(out / 1024 ** 3).toFixed(1)} ГиБ`);
    let verdict = "";
    const off = M.live && M.live.state === "offline";
    if (out && free < 0.5 && !off) verdict = " → запаса нет, возможен CUDA OOM при догрузке графов";
    else if (off && (rxMax > 1500 || rx > 1500))
      verdict = " → на шине чужая нагрузка: Slate к движку сейчас не подключён (offline)";
    else if (!off && (rxMax > 1500 || (live && rx > 1500))) verdict = " → decode упирается в шину, не в ядро";
    if (bits.length) {
      el.textContent = bits.join(" · ") + verdict;
      el.dataset.hot = verdict.includes("OOM") ? "1" : "0";
      el.hidden = false;
    } else {
      el.hidden = true;
    }
  };
  tick();
  setInterval(tick, 1000);
  bus();
}

/* ---- полоски «шина» и «VRAM» ----
   Одна из главных претензий к апстриму: PCIe и VRAM живут в разных местах
   (карта весов справа, всё остальное на вкладке Hardware), а на этом ноутбуке
   именно они и есть история. Здесь - две полоски: доля VRAM, уехавшая в RAM, и
   интенсивность чтения с шины относительно пика за минуту. Полоски живут в
   slate-ui.css, цвета берутся из текущей темы. */
function bus() {
  const host = document.querySelector(".col.exp");
  if (!host) return;
  let box = document.getElementById("bus");
  if (!box) {
    box = document.createElement("div");
    box.id = "bus";
    box.innerHTML = `<div class="brow" data-k="vram" title="Сколько гигабайт весов вообще не влезло в VRAM (включая эмбеддинги, 11.4 ГиБ). Это память и стартовая цена, но не весь трафик на токен."><span>не в VRAM</span><i><b></b></i><em></em></div>
                     <div class="brow" data-k="pcie" title="Чтение с шины прямо сейчас против пика за последние ~2 минуты. Именно это и есть потолок decode."><span>шина</span><i><b></b></i><em></em></div>`;
    host.append(box);
  }
  const peak = { pcie: 0 };
  const set = (k, share, text, hot) => {
    const row = box.querySelector(`[data-k="${k}"]`);
    row.querySelector("b").style.width = `${Math.min(100, Math.max(0, share * 100)).toFixed(1)}%`;
    row.querySelector("em").textContent = text;
    row.dataset.hot = hot ? "1" : "0";
  };
  const tick = () => {
    if (typeof M === "undefined" || !M) return;
    const g = ((M.hardware || {}).gpus || [])[0] || {}, eng = M.engine || {};
    const hist = ((M.history || {}).gpus || []).find(x => x.index === g.index) || {};
    const total = g.mem_total || 0;
    const host = (eng.host_weight_bytes || 0) + (eng.host_embedding_bytes || 0);
    const weights = (eng.gpu_weight_bytes || 0) + host;
    const rx = (hist.pcie_rx_mb || []).filter(v => typeof v === "number");
    const now = g.pcie_rx_mb || 0;
    /* пик берём из окна истории, а не накапливаем за сессию: иначе полоска
       «шина» через час простоя всё ещё показывала бы былой максимум как масштаб */
    const win = Math.max(now, ...rx);
    if (total && weights) {
      const share = host / weights;
      set("vram", share, `${(host / 1024 ** 3).toFixed(1)} из ${(weights / 1024 ** 3).toFixed(1)} ГиБ`, share > 0.3);
    } else {
      set("vram", 0, "нет разбора весов", false);
    }
    if (win > 1) {
      const mb = Math.round(now);
      set("pcie", now / win, `${mb.toLocaleString("en-US")} МБ/с (пик ${Math.round(win).toLocaleString("en-US")})`,
          now > 1500);
    } else {
      set("pcie", 0, "шина молчит", false);
    }
  };
  tick();
  setInterval(tick, 1000);
}

/* ---- Tokens per request: столбцов больше, сами они уже ----
   Апстрим (app.js) берёт последние 24 запроса и растягивает их на всю ширину: в узкой
   колонке (220 px) это давало ~9 CSS px на столбик, а после расширения колонки
   (slate-ui.css) - до 80 px при трёх запросах.

   Здесь: до 48 запросов, плотность постоянная (не меньше 18 слотов на ширину), столбик
   не шире 16 единиц viewBox (на колонке ~560 px это ~19 CSS px, как было). Если запросов
   меньше 18, столбики прижаты к правому краю: «Latest» всегда у свежего запроса, а
   пустое место слева - это история, которой ещё нет.

   ctxHistory объявлена на верхнем уровне классического скрипта, т.е. это свойство
   window; app.js вызывает её по имени, поэтому подмена работает без правок апстрима
   (тот же приём, что с heatAt). */
(function () {
  const MAX_REQS = 48;
  const MIN_SLOTS = 18;
  const MAX_BAR = 16;

  function ctxHistoryWide(reqs) {
    const h = reqs.slice(0, MAX_REQS).reverse().map(r => ({
      p: (r.prompt_tokens || 0) - clamp(r.reused || 0, 0, r.prompt_tokens || 0),
      g: r.output_tokens || 0
    }));
    if (!h.length) return `<h3>Токены по запросам</h3><div class="qnone">Запросов ещё не было</div>`;
    const W = 480, H = 100, slots = Math.max(h.length, MIN_SLOTS), step = W / slots;
    const bw = Math.min(step * .62, MAX_BAR), x0 = W - step * h.length;
    const top = nice(Math.max(1, ...h.map(r => r.p + r.g)) / 1.15);
    let g = "";
    h.forEach((r, i) => {
      let y = H; const x = x0 + i * step + (step - bw) / 2;
      [["p", "rgba(154, 164, 173, .5)"], ["g", "var(--accent)"]].forEach(([k, col]) => {
        const hh = r[k] / top * H; y -= hh;
        g += `<rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${bw.toFixed(1)}" height="${hh.toFixed(1)}" fill="${col}"/>`;
      });
    });
    return `<div class="cx-hist"><h3>Токены по запросам<span>Последние ${h.length}</span></h3>`
      + `<div class="lg"><span style="--c:rgba(154,164,173,.6)">Прочитано из промпта</span><span style="--c:var(--accent)">Сгенерировано</span></div><div class="cx-chart">`
      + `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="img" aria-label="Токены по запросам">`
      + `<line x1="0" x2="${W}" y1="${H}" y2="${H}" stroke="var(--line)"/><line x1="0" x2="${W}" y1="${H / 2}" y2="${H / 2}" stroke="var(--line-soft)" stroke-dasharray="2 4"/>${g}</svg>`
      + `<span class="tk" style="top:0">${kc(top)}</span><span class="tk" style="top:50%">${kc(top / 2)}</span><span class="tk" style="top:100%">0</span>`
      + `<div class="xl"><span>Старейшие</span><span>Последние</span></div></div></div>`;
  }

  if (typeof window.ctxHistory === "function") window.ctxHistory = ctxHistoryWide;
})();
