/* Standalone iPad display: a browser port of scheduler.py + the screen. No server; state lives in localStorage. */
(function () {
  "use strict";
  const KEY = "fiszki-ekran-v1";
  const $ = function (id) { return document.getElementById(id); };
  const DAY = 86400000;
  let cards = [], quotes = [], readings = { gospels: [], psalms: [] };
  let lastKey = "", barTimer = null, wakeLock = null, updateReady = false;

  const pad = function (n) { return String(n).padStart(2, "0"); };
  const iso = function (d) { return d.getFullYear() + "-" + pad(d.getMonth() + 1) + "-" + pad(d.getDate()); };
  const dayNo = function (s) { const p = s.split("-").map(Number); return Math.round(Date.UTC(p[0], p[1] - 1, p[2]) / DAY); };
  const clamp = function (v, lo, hi, def) { v = parseInt(v, 10); return isNaN(v) ? def : Math.max(lo, Math.min(hi, v)); };
  const esc = function (s) { return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) { return "&#" + c.charCodeAt(0) + ";"; }); };
  const lines = function (s) { return String(s).split("\n").map(function (x) { return x.trim(); }).filter(Boolean); };

  const defaults = {
    started: false, rot: 180, layout: "slides", set: "daily", planStart: iso(new Date()), planDay: 0, legend: true, cats: [],
    examName: "Egzamin", exam: "", theme: "paper", nightDark: true, wake: true,
    rhythm: true, hours: { gospel: [8, 9], psalm: [23, 24], night: [0, 8] }, cardsIn: "",
    offset: 0, anchor: Date.now(), pausedAt: 0, hard: [], known: [], own: [],
    note: { title: "", body: "", show: false },
    pomo: { active: false, paused: false, done: false, phase: "work", block: 1, blocks: 4, work: 25, rest: 5, task: "Powtórka diagnostyki różnicowej", endAt: 0, left: 0 },
  };
  function load() {
    let saved = {};
    try { saved = JSON.parse(localStorage.getItem(KEY)) || {}; } catch (_) {}
    const s = Object.assign({}, defaults, saved);
    ["hours", "note", "pomo"].forEach(function (k) { s[k] = Object.assign({}, defaults[k], saved[k]); });
    return s;
  }
  const S = load();
  function save() { try { localStorage.setItem(KEY, JSON.stringify(S)); } catch (_) {} }

  // ---------- plan and pool (same rules as scheduler.py) ----------
  function planDay(today) {
    if (S.planDay) return S.planDay;
    return Math.max(0, dayNo(today) - dayNo(S.planStart)) % 30 + 1;
  }
  function hardest(list, n) {
    const score = function (c) { return [/kazus/i.test(c.dzial) ? 1 : 0, (c.pulapki || []).length, (c.odroznic || []).length]; };
    return list.slice().sort(function (a, b) { const x = score(a), y = score(b); return y[0] - x[0] || y[1] - x[1] || y[2] - x[2]; }).slice(0, n);
  }
  function uniq(list) { const seen = new Set(); return list.filter(function (c) { return !seen.has(c.id) && seen.add(c.id); }); }
  function shuffled(list, seedText) {
    let h = 2166136261;
    for (const ch of seedText) h = Math.imul(h ^ ch.charCodeAt(0), 16777619);
    const out = list.slice();
    for (let i = out.length - 1; i > 0; i--) {
      h = Math.imul(h ^ (h >>> 15), 2246822507) + 1 | 0;
      const j = (h >>> 0) % (i + 1);
      const t = out[i]; out[i] = out[j]; out[j] = t;
    }
    return out;
  }
  function pool(today) {
    let all = cards.concat(S.own);
    if (S.cats.length) {
      const some = all.filter(function (c) { return S.cats.indexOf(c.dzial) !== -1; });
      if (some.length) all = some;
    }
    if (!all.length || S.set === "all") return all;
    const hard = all.filter(function (c) { return S.hard.indexOf(c.id) !== -1; });
    if (S.set === "hard") return hard.length ? hard : hardest(all, 12);
    const day = planDay(today), n = all.length;
    let daily;
    if (day <= 20) {
      const from = (day - 1) * 5, prev = day > 1 ? from - 5 : from + 5;
      daily = uniq([0, 1, 2, 3, 4].map(function (i) { return all[(from + i) % n]; }).concat([0, 1, 2, 3, 4].map(function (i) { return all[(prev + i) % n]; })));
    } else if (day <= 25) {
      daily = uniq(hard.concat(hardest(all, 15))).slice(0, 15);
    } else {
      const left = all.filter(function (c) { return S.known.indexOf(c.id) === -1; });
      daily = shuffled(left.length ? left : all, today);
    }
    return S.set === "mixed" ? uniq(hard.concat(daily)) : daily;
  }

  // ---------- position: card and slide share one clock, so they never drift apart ----------
  function position(list) {
    const now = S.pausedAt || Date.now(), rot = S.rot * 1000;
    const gone = Math.max(0, now - S.anchor), n = list.length || 1;
    const at = S.offset + Math.floor(gone / rot);
    return { at: at, idx: ((at % n) + n) % n, slide: S.layout === "slides" ? Math.min(2, Math.floor((gone % rot) / (rot / 3))) : 0 };
  }
  function goTo(at, slide) {
    const now = Date.now();
    S.offset = at; S.anchor = now - Math.ceil(slide * S.rot * 1000 / 3);
    if (S.pausedAt) S.pausedAt = now;
    save(); render();
  }
  function stepSlide(d) {
    const p = position(pool(iso(new Date())));
    if (S.layout !== "slides") return goTo(p.at + d, 0);
    const s = p.slide + d;
    goTo(p.at + (s > 2 ? 1 : s < 0 ? -1 : 0), (s + 3) % 3);
  }
  function stepCard(d) { goTo(position(pool(iso(new Date()))).at + d, 0); }

  // ---------- day rhythm and Pomodoro ----------
  function inWindow(h, w) { return w[0] < w[1] ? h >= w[0] && h < w[1] : w[0] > w[1] && (h >= w[0] || h < w[1]); }
  function scheduled(now) {
    if (!S.rhythm) return "cards";
    return ["night", "gospel", "psalm"].find(function (k) { return inWindow(now.getHours(), S.hours[k]); }) || "cards";
  }
  function currentView(now) {
    if (S.pomo.active) return "pomo";
    if (S.note.show) return "note";
    const v = scheduled(now);
    // "Pokaż fiszki" holds only until the current part of the day ends
    if (S.cardsIn && S.cardsIn !== v) { S.cardsIn = ""; save(); }
    return S.cardsIn ? "cards" : v;
  }
  function pomoTick() {
    const p = S.pomo;
    if (!p.active || p.paused || p.done) return;
    let changed = false;
    while (!p.done && Date.now() >= p.endAt) {
      changed = true;
      if (p.phase === "work") {
        if (p.block >= p.blocks) { p.done = true; p.left = 0; }
        else { p.phase = "rest"; p.endAt += p.rest * 60000; }
      } else { p.block++; p.phase = "work"; p.endAt += p.work * 60000; }
    }
    if (changed) save();
  }
  function pomoStart() {
    Object.assign(S.pomo, { active: true, paused: false, done: false, phase: "work", block: 1, endAt: Date.now() + S.pomo.work * 60000 });
    save(); render();
  }

  // ---------- views ----------
  const ul = function (a) { return "<ul>" + a.map(function (x) { return "<li>" + esc(x) + "</li>"; }).join("") + "</ul>"; };
  const sec = function (cls, title, body) { return body ? '<section class="' + cls + '"><h2>' + title + "</h2>" + body + "</section>" : ""; };
  const fit = function (cls, html) { return '<div class="fit ' + cls + '"><div class="in">' + html + "</div></div>"; };

  function legendHtml(c, slide) {
    if (!S.legend) return "";
    // The one-screen card keeps a shorter legend (as on the Pi) so the content stays large
    const slides = S.layout === "slides", keys = slides ? ["legenda_s" + (slide + 1)] : ["legenda_s1", "legenda_s2"];
    return [["skroty", "Skróty", 4], ["pojecia", "Pojęcia", 2]].map(function (t) {
      const m = Object.assign.apply(null, [{}].concat(keys.map(function (k) { return (c[k] || {})[t[0]]; })));
      const names = Object.keys(m).slice(0, slides ? 99 : t[2]);
      return names.length ? "<div><b>" + t[1] + "</b><span>" + names.map(function (k) { return "<b>" + esc(k) + "</b> = " + esc(m[k]); }).join(" · ") + "</span></div>" : "";
    }).join("");
  }
  function cardHtml(c, slide, meta) {
    const diffs = (c.odroznic || []).map(function (d) { return '<div class="diff"><b>' + esc(d.jednostka) + "</b><span>≠ " + esc(d.rozne) + "</span></div>"; }).join("");
    const pic = sec("", "Obraz z gabinetu", '<p class="serif">' + esc(c.obraz || "—") + "</p>");
    const core = (c.objawy_osiowe || []).length ? sec("core", "Objawy osiowe", ul(c.objawy_osiowe)) : "";
    const diff = diffs ? sec("wide diffs", "Z czym to pomylić (≠ co przesądza)", diffs) : "";
    const traps = (c.pulapki || []).length ? sec("traps", "▲ Pułapki i czerwone flagi", ul(c.pulapki)) : "";
    const org = sec("", "Organika i leki do wykluczenia", "<p>" + esc(c.organika || "—") + "</p>");
    const sys = c.roznica_systemowa ? sec("", "Różnica DSM-5 / ICD", '<p class="serif">' + esc(c.roznica_systemowa) + "</p>") : "";
    const single = S.layout === "single";
    const body = single ? pic + core + diff + traps + '<div class="two">' + org + sys + "</div>"
      : slide === 0 ? pic + core : slide === 1 ? diff || "<p>Brak różnicowania na tej fiszce.</p>" : traps + '<div class="two">' + org + sys + "</div>";
    const sy = c.systemy || {}, legend = legendHtml(c, slide);
    const codes = [["ICD-11", sy.icd11], ["ICD-10", sy.icd10], ["DSM-5", sy.dsm5]].filter(function (x) { return x[1]; }).map(function (x) { return x[0] + ": " + x[1]; }).join(" · ");
    const cls = single ? "single" : "s" + (slide + 1);
    return '<div class="head ' + cls + '"><div class="head-row"><h1>' + esc(c.tytul) + "</h1>" +
      (single ? "" : '<span class="pill">' + ["1 / 3 · Co to jest", "2 / 3 · Różnicowanie", "3 / 3 · Gabinet"][slide] + "</span>") +
      '</div><div class="sub"><span>Czas (ICD-11): ' + esc(c.czas_skrot || "—") + "</span><span>" + esc(c.dzial) + "</span></div></div>" +
      fit(cls, body) + (legend ? '<div class="legend">' + legend + "</div>" : "") +
      '<div class="foot"><span>' + esc(codes) + "</span><span>" + esc(meta) + "</span></div>";
  }
  function readingHead(title, ref) { return '<div class="head"><div class="head-row"><h1>' + title + '</h1><span class="pill">' + esc(ref) + "</span></div></div>"; }

  // Largest text that still fits the free height, up to a comfortable maximum
  function fitText() {
    const box = document.querySelector(".fit");
    if (!box) return;
    const inner = box.firstElementChild;
    inner.style.minHeight = ""; box.classList.remove("scroll");
    let lo = 0.62, hi = box.matches(".quote") ? 2.8 : Math.min(2.1, Math.max(1.1, box.clientWidth / 480));
    const ok = function (f) { box.style.setProperty("--f", f); return inner.offsetHeight <= box.clientHeight && inner.scrollWidth <= box.clientWidth + 1; };
    if (!ok(hi)) {
      for (let i = 0; i < 8; i++) { const mid = (lo + hi) / 2; if (ok(mid)) lo = mid; else hi = mid; }
      if (!ok(lo)) box.classList.add("scroll");
    }
    inner.style.minHeight = "100%";
  }

  function render(force) {
    pomoTick();
    const now = new Date(), today = iso(now), v = currentView(now), dn = dayNo(today);
    $("time").textContent = pad(now.getHours()) + ":" + pad(now.getMinutes());
    let date = ["nd", "pn", "wt", "śr", "cz", "pt", "sb"][now.getDay()] + ", " + pad(now.getDate()) + "." + pad(now.getMonth() + 1) + "." + now.getFullYear();
    if (S.exam && v !== "night") {
      const d = dayNo(S.exam) - dn;
      date += " · " + S.examName + ": " + (d > 1 ? "za " + d + " dni" : d === 1 ? "jutro" : d === 0 ? "dzisiaj" : "minęło");
    }
    $("date").textContent = date;
    $("mode").textContent = { cards: S.pausedAt ? "Różnicowanie · pauza" : "Różnicowanie", gospel: "Ewangelia", psalm: "Psalm", night: "", note: "Notatka", pomo: "Pomodoro" }[v];
    const theme = v === "night" && S.nightDark ? "night" : S.theme;
    if (document.documentElement.dataset.theme !== theme) {
      document.documentElement.dataset.theme = theme;
      document.querySelector('meta[name="theme-color"]').content = getComputedStyle(document.documentElement).getPropertyValue("--bg").trim();
    }

    let html = "", card = null;
    if (v === "cards") {
      const list = pool(today), p = position(list);
      card = list[p.idx];
      html = card ? cardHtml(card, p.slide, "Dzień " + planDay(today) + "/30 · Karta " + (p.idx + 1) + "/" + list.length + (S.hard.indexOf(card.id) !== -1 ? " · ★ trudna" : "")) : '<p class="msg">Brak fiszek do wyświetlenia.</p>';
    } else if (v === "gospel") {
      const g = readings.gospels[dn % readings.gospels.length];
      html = readingHead("Ewangelia", g.sigla) + fit("reading", g.tekst.split(/\n{2,}/).map(function (t) { return "<p>" + esc(t) + "</p>"; }).join(""));
    } else if (v === "psalm") {
      const g = readings.psalms[dn % readings.psalms.length];
      html = readingHead("Psalm", g.sigla) + fit("reading", '<p class="refrain">' + esc(g.refren) + "</p>" + '<div class="verses">' + g.zwrotki.map(function (t) { return '<p class="pre">' + esc(t) + "</p>"; }).join("") + "</div>");
    } else if (v === "night") {
      const q = quotes[(dn + Math.floor(now.getHours() / 4)) % quotes.length];
      html = fit("quote", "<p>„" + esc(q.tekst) + "”</p><small>" + esc(q.autor) + "</small>");
    } else if (v === "note") {
      html = '<div class="head"><h1>' + esc(S.note.title || "Notatka") + "</h1></div>" + fit("note", "<pre>" + esc(S.note.body) + "</pre>");
    } else {
      const p = S.pomo, left = p.done ? 0 : Math.ceil((p.paused ? p.left : p.endAt - Date.now()) / 60000);
      let segs = "";
      for (let i = 1; i <= p.blocks; i++) segs += '<i class="' + (p.done || i < p.block || (i === p.block && p.phase === "rest") ? "done" : i === p.block ? "now" : "") + '"></i>';
      html = '<div class="pomo"><h1>' + esc(p.task) + "</h1><p><b>" + (p.done ? "Ukończono" : p.paused ? "Pauza" : p.phase === "work" ? "Praca" : "Przerwa") + '</b></p><div class="num">' + left + "</div><p>min · blok " + p.block + " z " + p.blocks + '</p><div class="segs">' + segs + "</div></div>";
    }
    if (force || html !== lastKey) { lastKey = html; $("stage").innerHTML = html; fitText(); }
    syncBar(v, card);
    if (updateReady && !document.querySelector("dialog[open]") && $("bar").hidden) { updateReady = false; location.reload(); }
  }

  // ---------- panel ----------
  function press(id, on, text) { $(id).setAttribute("aria-pressed", String(on)); $(id).textContent = text; }
  function syncBar(v, card) {
    if ($("bar").hidden) return;
    $("bar-cards").hidden = v !== "cards"; $("bar-pomo").hidden = v !== "pomo";
    $("b-show-cards").hidden = v === "cards" || v === "pomo"; $("b-pomo").hidden = v === "pomo";
    $("b-slide").hidden = S.layout !== "slides";
    if (card) {
      const h = S.hard.indexOf(card.id) !== -1, k = S.known.indexOf(card.id) !== -1;
      press("b-hard", h, h ? "★ Trudna" : "☆ Trudna"); press("b-known", k, k ? "✓ Umiem" : "Umiem");
      press("b-pause", !!S.pausedAt, S.pausedAt ? "Wznów" : "Pauza");
    }
    const p = S.pomo;
    $("b-pomo-toggle").textContent = p.done ? "Zacznij od nowa" : p.paused ? "Wznów" : "Pauza";
    $("b-pomo-reset").hidden = p.done;
  }
  function showBar(on) {
    $("bar").hidden = !on; clearTimeout(barTimer);
    if (on) barTimer = setTimeout(function () { showBar(false); }, 12000);
    render();
  }
  function on(id, fn) { $(id).addEventListener("click", function () { fn(); if (!$("bar").hidden) showBar(true); }); }
  function toggleId(list) {
    const today = pool(iso(new Date())), c = today[position(today).idx];
    if (!c) return;
    const i = list.indexOf(c.id);
    if (i === -1) list.push(c.id); else list.splice(i, 1);
    save(); render();
  }
  on("b-prev", function () { stepCard(-1); }); on("b-next", function () { stepCard(1); }); on("b-slide", function () { stepSlide(1); });
  on("b-hard", function () { toggleId(S.hard); }); on("b-known", function () { toggleId(S.known); });
  on("b-pause", function () {
    if (S.pausedAt) { S.anchor += Date.now() - S.pausedAt; S.pausedAt = 0; } else S.pausedAt = Date.now();
    save();
  });
  on("b-show-cards", function () { S.note.show = false; const v = scheduled(new Date()); S.cardsIn = v === "cards" ? "" : v; save(); });
  on("b-pomo", pomoStart);
  on("b-pomo-toggle", function () {
    const p = S.pomo;
    if (p.done) return pomoStart();
    if (p.paused) { p.paused = false; p.endAt = Date.now() + p.left; } else { p.paused = true; p.left = Math.max(0, p.endAt - Date.now()); }
    save();
  });
  on("b-pomo-reset", function () {
    const p = S.pomo, ms = (p.phase === "work" ? p.work : p.rest) * 60000;
    p.left = ms; p.endAt = Date.now() + ms; save();
  });
  on("b-pomo-stop", function () { S.pomo.active = false; save(); });
  on("b-close", function () { $("bar").hidden = true; });
  on("b-settings", function () { $("bar").hidden = true; openSettings(); });

  let touch = null, swiped = false;
  $("stage").addEventListener("pointerdown", function (e) { touch = { x: e.clientX, y: e.clientY }; swiped = false; });
  $("stage").addEventListener("pointercancel", function () { touch = null; });
  $("stage").addEventListener("pointerup", function (e) {
    if (!touch) return;
    const dx = e.clientX - touch.x, dy = e.clientY - touch.y; touch = null;
    swiped = Math.abs(dx) > 12 || Math.abs(dy) > 12;
    if (Math.abs(dx) > 60 && Math.abs(dx) > 1.5 * Math.abs(dy) && currentView(new Date()) === "cards") stepSlide(dx < 0 ? 1 : -1);
  });
  // Toggled on click, not pointerup, so the same tap cannot also press a button of the panel that just appeared
  $("stage").addEventListener("click", function () { keepAwake(); if (!swiped) showBar($("bar").hidden); });
  document.addEventListener("keydown", function (e) {
    if (document.querySelector("dialog[open]") || e.target.tagName === "BUTTON") { return; }
    if (e.key === "ArrowRight" || e.key === "ArrowLeft") { if (currentView(new Date()) === "cards") stepSlide(e.key === "ArrowRight" ? 1 : -1); }
    else if (e.key === "Enter" || e.key === " ") { e.preventDefault(); showBar($("bar").hidden); }
    else if (e.key === "Escape") showBar(false);
  });

  // ---------- screen stays on ----------
  function wakeHint(text) { $("s-wake-hint").textContent = text; }
  const MANUAL = " Ustaw na iPadzie: Ustawienia → Ekran i jasność → Autoblokada → Nigdy.";
  async function keepAwake() {
    if (!S.wake) { if (wakeLock) { wakeLock.release(); wakeLock = null; } return wakeHint("iPad wygasi ekran tak jak zwykle."); }
    if (wakeLock || document.visibilityState !== "visible") return;
    if (!("wakeLock" in navigator)) return wakeHint("Ten iPad nie pozwala aplikacji utrzymać ekranu." + MANUAL);
    try {
      const lock = await navigator.wakeLock.request("screen");
      if (wakeLock) return void lock.release();
      wakeLock = lock;
      lock.addEventListener("release", function () { if (wakeLock === lock) wakeLock = null; });
      wakeHint("Działa: ekran nie zgaśnie, dopóki aplikacja jest otwarta. Podłącz ładowarkę.");
    } catch (_) { wakeHint("iPad odmówił (np. tryb niskiego zużycia energii)." + MANUAL); }
  }
  document.addEventListener("visibilitychange", function () { if (document.visibilityState === "visible") { keepAwake(); render(); } });

  // ---------- settings ----------
  const minutes = function (s) { return String(Math.round(s / 0.6) / 100).replace(".", ","); };
  const duration = function (s) { s = Math.round(s); const m = Math.floor(s / 60), r = s % 60; return [m ? m + " min" : "", r ? r + " s" : ""].filter(Boolean).join(" "); };
  function parseMinutes(text) {
    const t = text.toLowerCase().replace(/\s+/g, "").replace(/(m|min|minut|minuty|minuta)\.?$/, "").replace(/[.,]$/, "");
    const c = t.match(/^(\d+):([0-5]\d)$/);
    const s = c ? c[1] * 60 + +c[2] : /^\d+([.,]\d+)?$/.test(t) ? Math.round(t.replace(",", ".") * 60) : 0;
    return s >= 30 && s <= 1800 ? s : null;
  }
  function rotHint(bad) {
    $("s-rot-hint").className = bad ? "hint err" : "hint";
    $("s-rot-hint").textContent = bad ? "Wpisz liczbę od 0,5 do 30, np. 7 albo 2,5. Nadal: co " + duration(S.rot) + "."
      : "Teraz: co " + duration(S.rot) + (S.layout === "slides" ? ", każdy slajd ok. " + duration(S.rot / 3) : "") + ". Od 0,5 do 30 min.";
  }
  function ownList() {
    $("c-list").innerHTML = S.own.map(function (c) { return "<li><span>" + esc(c.tytul) + '</span><button data-id="' + esc(c.id) + '">Usuń</button></li>'; }).join("");
  }
  function catList() {
    const names = Array.from(new Set(cards.concat(S.own).map(function (c) { return c.dzial; })));
    $("s-cats").innerHTML = names.map(function (n) { return '<label><input type="checkbox" value="' + esc(n) + '"' + (S.cats.indexOf(n) !== -1 ? " checked" : "") + ">" + esc(n) + "</label>"; }).join("");
  }
  function openSettings() {
    const now = iso(new Date());
    $("s-rot").value = minutes(S.rot); rotHint();
    $("s-layout").value = S.layout; $("s-set").value = S.set; $("s-legend").checked = S.legend;
    const auto = Math.max(0, dayNo(now) - dayNo(S.planStart)) % 30 + 1;
    let opts = '<option value="0">Według daty (dziś ' + auto + ")</option>";
    for (let d = 1; d <= 30; d++) opts += '<option value="' + d + '">Dzień ' + d + (d <= 20 ? ": 10 fiszek" : d <= 25 ? ": 15 najtrudniejszych" : ": cała baza") + "</option>";
    $("s-day").innerHTML = opts; $("s-day").value = String(S.planDay);
    catList(); ownList();
    $("s-exam-name").value = S.examName; $("s-exam").value = S.exam;
    $("s-theme").value = S.theme; $("s-nightdark").checked = S.nightDark; $("s-wake").checked = S.wake;
    $("s-rhythm").checked = S.rhythm; $("s-hours").hidden = !S.rhythm;
    ["gospel", "psalm", "night"].forEach(function (k) { [0, 1].forEach(function (i) { $("h-" + k + "-" + i).value = S.hours[k][i]; }); });
    $("p-task").value = S.pomo.task; $("p-work").value = S.pomo.work; $("p-rest").value = S.pomo.rest; $("p-blocks").value = S.pomo.blocks;
    $("n-title").value = S.note.title; $("n-body").value = S.note.body; $("c-hint").textContent = "";
    $("settings").showModal(); $("settings").scrollTop = 0;
  }
  function change(id, fn) { $(id).addEventListener("change", function () { fn(this); save(); render(); }); }
  // Changing tempo or layout keeps the card on screen and restarts it from slide 1
  function keepCard(fn) { const at = position(pool(iso(new Date()))).at; fn(); goTo(at, 0); }
  change("s-rot", function (el) {
    const s = parseMinutes(el.value);
    if (s === null) return rotHint(true);
    if (s !== S.rot) keepCard(function () { S.rot = s; });
    el.value = minutes(s); rotHint();
  });
  $("s-rot").addEventListener("focus", function () { this.select(); });
  $("s-rot").addEventListener("keydown", function (e) { if (e.key === "Enter") this.blur(); });
  change("s-layout", function (el) { keepCard(function () { S.layout = el.value; }); rotHint(); });
  change("s-set", function (el) { S.set = el.value; goTo(0, 0); });
  change("s-day", function (el) { S.planDay = +el.value; goTo(0, 0); });
  change("s-legend", function (el) { S.legend = el.checked; });
  change("s-cats", function () { S.cats = Array.from(document.querySelectorAll("#s-cats input:checked"), function (x) { return x.value; }); goTo(0, 0); });
  change("s-exam-name", function (el) { S.examName = el.value.trim() || "Egzamin"; });
  change("s-exam", function (el) { S.exam = el.value; });
  change("s-theme", function (el) { S.theme = el.value; });
  change("s-nightdark", function (el) { S.nightDark = el.checked; });
  change("s-wake", function (el) { S.wake = el.checked; keepAwake(); });
  change("s-rhythm", function (el) { S.rhythm = el.checked; S.cardsIn = ""; $("s-hours").hidden = !S.rhythm; });
  ["gospel", "psalm", "night"].forEach(function (k) {
    [0, 1].forEach(function (i) {
      change("h-" + k + "-" + i, function (el) { const w = S.hours[k].slice(); w[i] = clamp(el.value, 0, 24, w[i]); el.value = w[i]; S.hours = Object.assign({}, S.hours, { [k]: w }); });
    });
  });
  change("p-task", function (el) { S.pomo.task = el.value.trim() || "Sesja nauki"; });
  [["work", 5, 90], ["rest", 1, 30], ["blocks", 1, 8]].forEach(function (f) {
    change("p-" + f[0], function (el) { el.value = S.pomo[f[0]] = clamp(el.value, f[1], f[2], S.pomo[f[0]]); });
  });
  change("n-title", function (el) { S.note.title = el.value.trim(); });
  change("n-body", function (el) { S.note.body = el.value.replace(/\s+$/, ""); });
  $("n-show").addEventListener("click", function () { if (!S.note.body && !S.note.title) return $("n-body").focus(); S.note.show = true; S.pomo.active = false; save(); $("settings").close(); render(); });
  $("c-add").addEventListener("click", function () {
    const title = $("c-title").value.trim();
    if (!title) { $("c-hint").textContent = "Wpisz tytuł fiszki."; return $("c-title").focus(); }
    S.own.push({
      id: "wlasna-" + Date.now(), tytul: title, dzial: "Własne", czas_skrot: $("c-time").value.trim(), systemy: {}, obraz: $("c-pic").value.trim(),
      objawy_osiowe: lines($("c-core").value), pulapki: lines($("c-trap").value), organika: $("c-org").value.trim(), roznica_systemowa: "",
      odroznic: lines($("c-diff").value).map(function (l) { const i = l.indexOf("="); return i < 0 ? { jednostka: l, rozne: "—" } : { jednostka: l.slice(0, i).trim(), rozne: l.slice(i + 1).trim() }; }),
    });
    ["c-title", "c-time", "c-pic", "c-core", "c-diff", "c-trap", "c-org"].forEach(function (id) { $(id).value = ""; });
    $("c-hint").textContent = "Dodano. Aby ćwiczyć tylko własne, zaznacz dział „Własne”.";
    save(); ownList(); catList(); render();
  });
  $("c-list").addEventListener("click", function (e) {
    const id = e.target.dataset.id, c = S.own.find(function (x) { return x.id === id; });
    if (!c || !confirm("Usunąć fiszkę „" + c.tytul + "”?")) return;
    S.own = S.own.filter(function (x) { return x.id !== id; });
    if (!S.own.length) S.cats = S.cats.filter(function (n) { return n !== "Własne"; });
    save(); ownList(); catList(); render();
  });
  $("set-close").addEventListener("click", function () { $("settings").close(); });
  $("settings").addEventListener("close", function () { render(true); });

  // ---------- start ----------
  $("st-go").addEventListener("click", function () {
    if ($("st-exam").value) S.exam = $("st-exam").value;
    if (!S.started) { S.started = true; S.anchor = Date.now(); S.offset = 0; }
    save(); $("start").close(); keepAwake(); render(true);
  });
  new ResizeObserver(fitText).observe($("stage"));

  Promise.all(["fiszki", "ksiazka_cytaty", "czytania"].map(function (n) {
    return fetch("data/" + n + ".json").then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); });
  })).then(function (d) {
    cards = d[0]; quotes = d[1]; readings = d[2];
    render(); setInterval(render, 1000); keepAwake();
    const installed = navigator.standalone === true || matchMedia("(display-mode: standalone)").matches;
    $("install").hidden = installed; $("st-exam").value = S.exam;
    if (!S.started) $("start").showModal();
  }).catch(function () {
    $("stage").innerHTML = '<p class="msg">Nie udało się wczytać fiszek. Połącz się z internetem i otwórz aplikację ponownie.</p>';
  });

  if ("serviceWorker" in navigator) {
    const had = !!navigator.serviceWorker.controller;
    navigator.serviceWorker.addEventListener("controllerchange", function () { if (had) updateReady = true; });
    navigator.serviceWorker.register("sw.js", { updateViaCache: "none" }).then(function (r) { setInterval(function () { r.update().catch(function () {}); }, 3600000); }).catch(function () {});
  }
  if (navigator.storage && navigator.storage.persist) navigator.storage.persist().catch(function () {});
})();
