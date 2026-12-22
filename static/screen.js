/* E-Ink screen controller (Swiss Editorial Edition):
 * - Polls ONLY GET /api/state (every 15s, no 1s clock ticks)
 * - Supports 2-slide default layout (huge readable fonts) and 1-screen compact layout
 * - Anti-ghosting full-screen flash when refresh_epoch increments
 * - USB-HID / keyboard 1x/2x/3x/long-press gestures (deduplicated with backend evdev)
 * - Reports overflow metrics to /control simulator iframe
 */

(function () {
  "use strict";

  const POLL_INTERVAL_MS = 15000;
  let lastRenderHash = "";
  let lastRefreshEpoch = null;
  let loadedVersion = null;
  let pollInFlight = false;
  let hasRenderedOnce = false;

  const $app = document.getElementById("app");
  const $time = document.getElementById("clock-time");
  const $date = document.getElementById("clock-date");
  const $mode = document.getElementById("header-mode");
  const $stage = document.getElementById("stage");
  const $flash = document.getElementById("eink-flash");

  function esc(str) {
    return String(str == null ? "" : str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function fetchWithTimeout(url, options, timeoutMs) {
    const opts = Object.assign({}, options || {});
    if (typeof AbortController === "undefined") {
      return fetch(url, opts);
    }
    const ctrl = new AbortController();
    const timer = setTimeout(function () {
      ctrl.abort();
    }, timeoutMs || 8000);
    opts.signal = ctrl.signal;
    return fetch(url, opts).finally(function () {
      clearTimeout(timer);
    });
  }

  function triggerAntiGhostingFlash() {
    $flash.style.background = "#000000";
    $flash.style.display = "block";
    setTimeout(function () {
      $flash.style.background = "#FFFFFF";
      setTimeout(function () {
        $flash.style.display = "none";
      }, 140);
    }, 140);
  }

  function buildFooter(state, card, c) {
    const sys = (card && card.systemy) || {};
    const codeParts = [];
    if (sys.icd11) codeParts.push("ICD-11: " + sys.icd11);
    if (sys.icd10) codeParts.push("ICD-10: " + sys.icd10);
    if (sys.dsm5) codeParts.push("DSM-5: " + sys.dsm5);

    const metaParts = [
      "Dzień " + state.plan_day + "/30",
      "Karta " + c.index + "/" + c.total,
    ];
    if (c.is_hard) metaParts.push("★ TRUDNA");

    return (
      '<footer class="fc-footer">' +
        '<div class="fc-codes">' + esc(codeParts.join(" · ")) + "</div>" +
        '<div class="fc-meta-right">' + esc(metaParts.join(" · ")) + "</div>" +
      "</footer>"
    );
  }

  function buildLegendHtml(legend) {
    if (!legend || typeof legend !== "object") return "";
    const skroty = legend.skroty && typeof legend.skroty === "object" ? Object.keys(legend.skroty) : [];
    const pojecia = legend.pojecia && typeof legend.pojecia === "object" ? Object.keys(legend.pojecia) : [];
    if (!skroty.length && !pojecia.length) return "";
    let rows = "";
    if (skroty.length) {
      const txt = skroty.map(function (k) { return "<strong>" + esc(k) + "</strong> = " + esc(legend.skroty[k]); }).join(" · ");
      rows += '<div class="legend-row"><span class="legend-lbl">SKRÓTY</span><span class="legend-val">' + txt + "</span></div>";
    }
    if (pojecia.length) {
      const txt = pojecia.map(function (k) { return "<strong>" + esc(k) + "</strong> = " + esc(legend.pojecia[k]); }).join(" · ");
      rows += '<div class="legend-row"><span class="legend-lbl">POJĘCIA</span><span class="legend-val">' + txt + "</span></div>";
    }
    return '<div class="fc-legend">' + rows + "</div>";
  }

  function renderFlashcard(state) {
    const c = state.content || {};
    const card = c.card;
    if (!card || typeof card !== "object") {
      return '<div class="loading-msg">Brak fiszek do wyświetlenia.</div>';
    }

    const layout = c.card_layout || state.card_layout || "slides";
    const slide = c.slide || 1;
    const totalSlides = c.total_slides || 3;
    const odroznic = Array.isArray(card.odroznic) ? card.odroznic : [];
    const pulapki = Array.isArray(card.pulapki) ? card.pulapki : [];
    const osiowe = Array.isArray(card.objawy_osiowe) ? card.objawy_osiowe : [];

    const pillLabels = {
      1: "1 / 3 · CO TO JEST",
      2: "2 / 3 · RÓŻNICOWANIE",
      3: "3 / 3 · GABINET",
    };
    const slidePill = layout === "slides" && totalSlides > 1
      ? '<span class="fc-slide-pill fc-slide-pill-dark">' + esc(pillLabels[slide] || (slide + " / " + totalSlides)) + "</span>"
      : "";

    const headerHtml =
      '<div class="fc-head">' +
        '<div class="fc-head-top">' +
          '<div class="fc-title">' + esc(card.tytul) + "</div>" +
          slidePill +
        "</div>" +
        '<div class="fc-head-sub">' +
          '<div class="fc-duration">Czas (ICD-11): ' + esc(card.czas_skrot || "—") + "</div>" +
          '<div class="fc-dzial">' + esc(card.dzial || "") + "</div>" +
        "</div>" +
      "</div>";

    let bodyHtml = "";
    const legendKey = "legenda_s" + slide;
    const legendHtml = buildLegendHtml(card[legendKey] || card.legenda_s1);

    if (layout === "slides" && slide === 1) {
      const axHtml = osiowe.map(function (it) { return "<li>" + esc(it) + "</li>"; }).join("");
      bodyHtml =
        '<div class="fc-body">' +
          '<div class="sec-label">Obraz z gabinetu</div>' +
          '<div class="fc-obraz">' + esc(card.obraz || card.tlo_organiczne || "—") + "</div>" +
          (axHtml ? '<div class="sec-label" style="margin-top:16px;">Objawy osiowe</div><ul class="ax-grid">' + axHtml + "</ul>" : "") +
        "</div>";
    } else if (layout === "slides" && slide === 2) {
      const rows = odroznic
        .filter(function (row) { return row && typeof row === "object"; })
        .map(function (row) {
          return (
            '<div class="diff-row">' +
              '<div class="diff-unit">' + esc(row.jednostka) + "</div>" +
              '<div class="diff-detail">' +
                '<div class="diff-key">≠ ' + esc(row.rozne) + "</div>" +
              "</div>" +
            "</div>"
          );
        })
        .join("");
      bodyHtml =
        '<div class="fc-body">' +
          '<div class="sec-label">Z czym to pomylić (≠ co przesądza)</div>' +
          '<div class="diff-list">' + rows + "</div>" +
        "</div>";
    } else if (layout === "slides" && slide === 3) {
      const redflags = pulapki.map(function (p) { return "<li>" + esc(p) + "</li>"; }).join("");
      const sysNote = card.roznica_systemowa || card.uwaga_systemowa || "";
      const sysNoteHtml = sysNote
        ? '<div><div class="sec-label">Różnica DSM-5 / ICD-10</div><div class="sysnote-text">' + esc(sysNote) + "</div></div>"
        : "";
      bodyHtml =
        '<div class="fc-body">' +
          '<div class="slide2-grid">' +
            '<div class="redflag-col">' +
              '<div class="sec-label">▲ Pułapki i czerwone flagi</div>' +
              '<ul class="rf-list">' + redflags + "</ul>" +
            "</div>" +
            '<div class="organic-col">' +
              '<div>' +
                '<div class="sec-label">Organika i leki do wykluczenia</div>' +
                '<div class="organic-text">' + esc(card.organika || card.tlo_organiczne || "—") + "</div>" +
              "</div>" +
              sysNoteHtml +
            "</div>" +
          "</div>" +
        "</div>";
    } else {
      const rows = odroznic.slice(0, 3).map(function (row) {
        return '<div class="single-diff-row"><div class="single-unit">' + esc(row.jednostka) + '</div><div class="single-key">≠ ' + esc(row.rozne) + "</div></div>";
      }).join("");
      const redflags = pulapki.slice(0, 2).map(function (p) { return "<li>" + esc(p) + "</li>"; }).join("");
      bodyHtml =
        '<div class="fc-body">' +
          '<div class="fc-obraz-sm">' + esc(card.obraz || "") + "</div>" +
          '<div class="single-grid">' +
            '<div><div class="sec-label">Różnicowanie</div>' + rows + "</div>" +
            '<div class="single-side"><div class="single-rf-box"><div class="sec-label">▲ Pułapki</div><ul class="single-rf-list">' + redflags + "</ul></div></div>" +
          "</div>" +
        "</div>";
    }

    return '<div class="fc-wrap">' + headerHtml + bodyHtml + legendHtml + buildFooter(state, card, c) + "</div>";
  }

  function renderGospel(state) {
    const g = state.content || {};
    const paras = String(g.tekst || "")
      .split(/\n{2,}/)
      .filter(Boolean)
      .map(function (p) { return "<p>" + esc(p) + "</p>"; })
      .join("");

    return (
      '<div class="liturgy-wrap">' +
        '<div class="liturgy-head">' +
          '<div class="liturgy-title">' + esc(g.tytul || "Ewangelia dnia") + "</div>" +
          '<div class="liturgy-sigla">' + esc(g.sigla || "") + "</div>" +
        "</div>" +
        '<div class="gospel-columns">' + paras + "</div>" +
      "</div>"
    );
  }

  function renderPsalm(state) {
    const p = state.content || {};
    const zwrotki = Array.isArray(p.zwrotki) ? p.zwrotki : [];
    const stanzas = zwrotki
      .map(function (z) { return '<div class="psalm-stanza">' + esc(z) + "</div>"; })
      .join("");

    return (
      '<div class="liturgy-wrap">' +
        '<div class="liturgy-head">' +
          '<div class="liturgy-title">Psalm dnia</div>' +
          '<div class="liturgy-sigla">' + esc(p.sigla || "") + "</div>" +
        "</div>" +
        '<div class="psalm-refren">„' + esc(p.refren || "") + '”</div>' +
        '<div class="psalm-stanzas">' + stanzas + "</div>" +
      "</div>"
    );
  }

  function renderNight(state) {
    const q = (state.content && state.content.quote) || { tekst: "Dobranoc.", autor: "" };
    return (
      '<div class="night-wrap">' +
        '<div class="night-eyebrow">SŁOWO NA SPOKOJNĄ NOC</div>' +
        '<div class="night-quote">„' + esc(q.tekst) + '”</div>' +
        (q.autor ? '<div class="night-author">' + esc(q.autor) + "</div>" : "") +
      "</div>"
    );
  }

  function renderPomodoro(state) {
    const p = state.content || {};
    const total = Math.max(1, Math.min(8, Number(p.total_blocks) || 4));
    const block = p.block || 1;
    const isBreak = p.phase === "break";
    const statusMap = {
      running: isBreak ? "○ PRZERWA" : "● PRACA",
      paused: "|| PAUZA",
      finished: "✓ UKOŃCZONO",
      idle: "GOTOWY",
    };
    const phaseLabel = statusMap[p.status] || "POMODORO";

    const segs = [];
    for (let i = 1; i <= total; i++) {
      let cls = "pomo-seg";
      if (p.status === "finished" || i < block) {
        cls += " pomo-seg-done";
      } else if (i === block) {
        cls += " pomo-seg-active";
      }
      segs.push('<div class="' + cls + '"></div>');
    }

    return (
      '<div class="pomo-wrap">' +
        '<div class="pomo-top">' +
          '<div class="pomo-task">' + esc(p.task_name || "Sesja nauki") + "</div>" +
          '<div class="pomo-phase">' + esc(phaseLabel) + "</div>" +
        "</div>" +
        '<div class="pomo-center">' +
          '<div><span class="pomo-minutes">' + esc(p.remaining_minutes) + '</span><span class="pomo-unit">min</span></div>' +
          '<div class="pomo-sub">Blok ' + esc(block) + " z " + esc(total) + " · Praca " + esc(p.work_minutes) + " min / Przerwa " + esc(p.break_minutes) + " min</div>" +
          '<div class="pomo-segments" style="grid-template-columns: repeat(' + total + ', 1fr);">' + segs.join("") + "</div>" +
        "</div>" +
        '<div class="pomo-footer">1× start/pauza · 2× reset · 3× wstecz · przytrzymaj 2 s: powrót</div>' +
      "</div>"
    );
  }

  function renderNote(state) {
    const n = state.content || {};
    return (
      '<div class="note-wrap">' +
        '<div class="note-title">' + esc(n.title || "Notatka / Akordy") + "</div>" +
        '<div class="note-body">' + esc(n.body || "(Wpisz treść notatki w panelu /control)") + "</div>" +
      "</div>"
    );
  }

  function checkAndReportOverflow(state) {
    if (window.parent === window) return;
    const stageOverflow = $stage.scrollHeight > $stage.clientHeight + 2;
    const bodyEl = $stage.querySelector(".fc-body");
    const bodyOverflow = bodyEl ? bodyEl.scrollHeight > bodyEl.clientHeight + 2 : false;
    const hasOverflow = stageOverflow || bodyOverflow;

    window.parent.postMessage(
      {
        type: "eink-metrics",
        overflow: hasOverflow,
        view: state.view,
        hasSystemDiff: Boolean(state.content && state.content.has_system_diff),
      },
      "*"
    );
  }

  function render(state) {
    if (!state || typeof state !== "object") return;

    // Reload kiosk page automatically once if backend version changed after OTA
    if (state.version) {
      if (loadedVersion && loadedVersion !== state.version && window.parent === window) {
        window.location.reload();
        return;
      }
      loadedVersion = state.version;
    }

    hasRenderedOnce = true;
    const clock = state.clock || {};
    $time.textContent = clock.time || "--:--";
    $date.textContent = (clock.weekday ? clock.weekday + ", " : "") + (clock.date || "");
    $mode.textContent = state.header_label || "";

    $app.classList.toggle("view-night", state.view === "night");

    if (lastRefreshEpoch !== null && state.refresh_epoch !== lastRefreshEpoch) {
      triggerAntiGhostingFlash();
    }
    lastRefreshEpoch = state.refresh_epoch;

    const renderKey = JSON.stringify({
      view: state.view,
      header: state.header_label,
      content: state.content,
      plan_day: state.plan_day,
    });

    if (renderKey !== lastRenderHash) {
      lastRenderHash = renderKey;
      let html = "";
      if (state.view === "flashcards") html = renderFlashcard(state);
      else if (state.view === "gospel") html = renderGospel(state);
      else if (state.view === "psalm") html = renderPsalm(state);
      else if (state.view === "night") html = renderNight(state);
      else if (state.view === "pomodoro") html = renderPomodoro(state);
      else if (state.view === "note") html = renderNote(state);
      $stage.innerHTML = html;
    }

    setTimeout(function () { checkAndReportOverflow(state); }, 50);
  }

  function poll() {
    if (pollInFlight) return;
    pollInFlight = true;
    fetchWithTimeout("/api/state", { cache: "no-store" }, 8000)
      .then(function (r) {
        if (!r.ok) throw new Error("HTTP " + r.status);
        return r.json();
      })
      .then(render)
      .catch(function () {
        if (!hasRenderedOnce) {
          $stage.innerHTML = '<div class="loading-msg">Czekam na serwer E-Ink...</div>';
        }
      })
      .finally(function () {
        pollInFlight = false;
      });
  }

  window.addEventListener("message", function (ev) {
    if (ev.data && ev.data.type === "eink-poll-now") {
      poll();
    }
  });

  // Keyboard / USB HID button gesture support inside kiosk browser
  let pressStart = null;
  let clickCount = 0;
  let clickTimer = null;

  function sendGesture(gesture) {
    fetchWithTimeout("/api/button", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ gesture: gesture, source: "browser" }),
    }, 6000)
      .then(function () { poll(); })
      .catch(function () {});
  }

  window.addEventListener("keydown", function (ev) {
    if (ev.repeat) return;
    if (["Space", "Enter", "F13", "PageDown", "PageUp"].indexOf(ev.code) === -1) return;
    ev.preventDefault();
    pressStart = Date.now();
  });

  window.addEventListener("keyup", function (ev) {
    if (pressStart === null) return;
    if (["Space", "Enter", "F13", "PageDown", "PageUp"].indexOf(ev.code) === -1) return;
    ev.preventDefault();
    const dur = Date.now() - pressStart;
    pressStart = null;

    if (dur >= 2000) {
      clearTimeout(clickTimer);
      clickCount = 0;
      sendGesture("long_press");
      return;
    }

    clickCount += 1;
    clearTimeout(clickTimer);
    clickTimer = setTimeout(function () {
      const c = clickCount;
      clickCount = 0;
      if (c === 1) sendGesture("click1");
      else if (c === 2) sendGesture("click2");
      else if (c >= 3) sendGesture("click3");
    }, 520);
  });

  poll();
  setInterval(poll, POLL_INTERVAL_MS);
})();
