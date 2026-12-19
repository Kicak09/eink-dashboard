(function () {
  "use strict";

  let currentState = null;
  let simLoaded = false;
  let toastTimer = null;

  const $statusMain = document.getElementById("status-main");
  const $statusSub = document.getElementById("status-sub");
  const $btnReturn = document.getElementById("btn-auto-return");
  const $simViewport = document.getElementById("sim-viewport");
  const $simFrame = document.getElementById("sim-frame");
  const $simRes = document.getElementById("sim-res");
  const $badgeOverflow = document.getElementById("badge-overflow");
  const $badgeFitOk = document.getElementById("badge-fit-ok");
  const $badgeSysDiff = document.getElementById("badge-sys-diff");
  const $planDay = document.getElementById("plan-day-select");
  const $advancedDetails = document.getElementById("advanced-details");
  const $toast = document.getElementById("toast");

  function showToast(msg) {
    $toast.textContent = msg;
    $toast.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () {
      $toast.classList.remove("show");
    }, 1800);
  }

  (function initDaySelect() {
    const optAuto = document.createElement("option");
    optAuto.value = "auto";
    optAuto.textContent = "Automatyczny (według daty)";
    $planDay.appendChild(optAuto);
    for (let d = 1; d <= 30; d++) {
      const opt = document.createElement("option");
      opt.value = String(d);
      const phase = d <= 20 ? "10 fiszek dziennie" : d <= 25 ? "15 najtrudniejszych" : "cała baza";
      opt.textContent = "Dzień " + d + " — " + phase;
      $planDay.appendChild(opt);
    }
  })();

  function resizeSimulator() {
    if (!simLoaded) return;
    const parts = ($simRes.value || "1280x800").split("x").map(Number);
    const w = parts[0] || 1280;
    const h = parts[1] || 800;
    const availW = $simViewport.clientWidth || 320;
    const scale = Math.min(1, availW / w);
    $simFrame.style.width = w + "px";
    $simFrame.style.height = h + "px";
    $simFrame.style.transform = "scale(" + scale + ")";
    $simViewport.style.height = Math.round(h * scale) + "px";
  }

  function nudgePreview() {
    if (!simLoaded) return;
    try {
      $simFrame.contentWindow.postMessage({ type: "eink-poll-now" }, "*");
    } catch (_) {}
  }

  // Lazy-load 10.1" simulator iframe only when user opens "Więcej ustawień i podgląd"
  $advancedDetails.addEventListener("toggle", function () {
    if ($advancedDetails.open) {
      if (!simLoaded) {
        simLoaded = true;
        $simFrame.src = "/";
      }
      setTimeout(resizeSimulator, 60);
    }
  });

  function apiPost(url, body, feedback) {
    return fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {}),
    })
      .then(function (r) { return r.json(); })
      .then(function (data) {
        if (data && data.state) applyState(data.state);
        else loadState();
        nudgePreview();
        if (feedback) showToast(feedback);
        return data;
      });
  }

  function applyState(state) {
    currentState = state;
    const c = state.content || {};
    const p = state.pomodoro || {};

    if (state.view === "flashcards" && c.card) {
      $statusMain.textContent = c.card.tytul;
      const slideTxt = c.total_slides > 1 ? " · Slajd " + c.slide + "/" + c.total_slides : "";
      $statusSub.textContent = "Fiszka " + c.index + "/" + c.total + slideTxt + " · Dzień " + state.plan_day + "/30";
    } else if (state.view === "pomodoro") {
      $statusMain.textContent = "Pomodoro: " + p.remaining_minutes + " min (" + (p.status === "paused" ? "pauza" : p.phase === "break" ? "przerwa" : "praca") + ")";
      $statusSub.textContent = p.task_name + " · Blok " + p.block + "/" + p.total_blocks;
    } else {
      $statusMain.textContent = "Teraz: " + state.header_label;
      $statusSub.textContent = (state.clock ? state.clock.time + " · " + state.clock.date : "") + " · Dzień " + state.plan_day + "/30";
    }

    // Show return-to-auto button ONLY when not in automatic mode
    const isManual = state.mode !== "auto" || p.active;
    $btnReturn.classList.toggle("hidden", !isManual);

    // Highlight active buttons
    document.querySelectorAll("[data-mode]").forEach(function (btn) {
      btn.classList.toggle("active", btn.getAttribute("data-mode") === state.mode && !p.active);
    });

    document.getElementById("btn-layout-slides").classList.toggle("active", state.card_layout !== "single");
    document.getElementById("btn-layout-single").classList.toggle("active", state.card_layout === "single");
    document.getElementById("btn-rot-180").classList.toggle("active", state.rotation_seconds === 180);
    document.getElementById("btn-rot-300").classList.toggle("active", state.rotation_seconds === 300);

    $planDay.value = state.plan_day_override ? String(state.plan_day_override) : "auto";

    const btnHard = document.getElementById("btn-toggle-hard");
    const btnMaster = document.getElementById("btn-toggle-master");
    btnHard.classList.toggle("active", Boolean(c.is_hard));
    btnHard.textContent = c.is_hard ? "★ Trudna" : "☆ Trudna";
    btnMaster.classList.toggle("active", Boolean(c.is_mastered));
    btnMaster.textContent = c.is_mastered ? "✓ Umiem" : "✓ Umiem";

    // Pomodoro main button state
    const $pomoToggle = document.getElementById("btn-pomo-toggle");
    const $pomoStop = document.getElementById("btn-pomo-stop");
    if (p.active && p.status === "running") {
      $pomoToggle.textContent = "❚❚ Pauza (" + p.remaining_minutes + " min)";
      $pomoStop.classList.remove("hidden");
    } else if (p.active && p.status === "paused") {
      $pomoToggle.textContent = "▶ Wznów (" + p.remaining_minutes + " min)";
      $pomoStop.classList.remove("hidden");
    } else {
      $pomoToggle.textContent = "▶ Włącz Pomodoro (" + (p.work_minutes || 25) + " min)";
      $pomoStop.classList.add("hidden");
    }

    const $task = document.getElementById("pomo-task");
    if (document.activeElement !== $task) $task.value = p.task_name || "";
    const $blocks = document.getElementById("pomo-blocks");
    if (document.activeElement !== $blocks) $blocks.value = p.total_blocks || 4;
    const $work = document.getElementById("pomo-work");
    if (document.activeElement !== $work) $work.value = p.work_minutes || 25;
    const $break = document.getElementById("pomo-break");
    if (document.activeElement !== $break) $break.value = p.break_minutes || 5;

    const $nTitle = document.getElementById("note-title");
    const $nBody = document.getElementById("note-body");
    if (document.activeElement !== $nTitle && state.note) $nTitle.value = state.note.title || "";
    if (document.activeElement !== $nBody && state.note) $nBody.value = state.note.body || "";
  }

  function loadState() {
    fetch("/api/state", { cache: "no-store" })
      .then(function (r) { return r.json(); })
      .then(applyState)
      .catch(function () {});
  }

  window.addEventListener("message", function (ev) {
    if (!ev.data || ev.data.type !== "eink-metrics") return;
    $badgeOverflow.classList.toggle("hidden", !ev.data.overflow);
    $badgeFitOk.classList.toggle("hidden", Boolean(ev.data.overflow));
    $badgeSysDiff.classList.toggle("hidden", !ev.data.hasSystemDiff);
  });

  document.querySelectorAll("[data-mode]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      apiPost("/api/mode", { mode: btn.getAttribute("data-mode") }, "Zmieniono tryb ✓");
    });
  });

  $btnReturn.addEventListener("click", function () {
    apiPost("/api/mode", { mode: "auto" }, "Tryb automatyczny ✓");
  });

  document.getElementById("btn-refresh-eink").addEventListener("click", function () {
    apiPost("/api/refresh", {}, "Odświeżono ekran ✓");
  });

  document.getElementById("btn-restart-kiosk").addEventListener("click", function () {
    apiPost("/api/restart-kiosk", {}, "Restartuję ekran E-Ink...");
  });

  const $otaBox = document.getElementById("ota-status-box");
  const $chkAutoUpdate = document.getElementById("chk-auto-update");
  let otaPollTimer = null;

  function loadOtaStatus() {
    fetch("/api/ota-status", { cache: "no-store" })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        if (!d) return;
        $chkAutoUpdate.checked = Boolean(d.auto_update_on_boot);
        const st = d.status || {};
        $otaBox.textContent = "Wersja: " + (d.version || "?") + (st.step ? " · " + st.step : "") + (st.error ? " · BŁĄD: " + st.error : "");
        if (st.state === "ok" || st.state === "error") {
          clearInterval(otaPollTimer);
          otaPollTimer = null;
        }
      })
      .catch(function () {
        $otaBox.textContent = "Trwa restart serwera po aktualizacji...";
      });
  }

  function startOta(full) {
    if (full && !confirm("Uruchomić pełną aktualizację wraz z usługami systemowymi? Potrwa ok. 1–2 min.")) return;
    showToast("Uruchamiam aktualizację z GitHuba...");
    $otaBox.textContent = "Pobieram aktualizację z GitHuba...";
    fetch("/api/update", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ full: Boolean(full) }),
    })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        if (!d || !d.ok) {
          const err = (d && d.error) || "Błąd aktualizacji";
          $otaBox.textContent = "BŁĄD: " + err;
          showToast(err);
          return;
        }
        showToast(d.message || "Aktualizacja uruchomiona ✓");
        clearInterval(otaPollTimer);
        otaPollTimer = setInterval(loadOtaStatus, 2500);
      })
      .catch(function () { showToast("Błąd połączenia"); });
  }

  document.getElementById("btn-ota-update").addEventListener("click", function () { startOta(false); });
  document.getElementById("btn-ota-full").addEventListener("click", function () { startOta(true); });

  $chkAutoUpdate.addEventListener("change", function () {
    apiPost("/api/auto-update", { enabled: $chkAutoUpdate.checked }, $chkAutoUpdate.checked ? "Auto-aktualizacja włączona ✓" : "Auto-aktualizacja wyłączona");
  });

  document.getElementById("btn-reboot-pi").addEventListener("click", function () {
    if (!confirm("Zrestartować całe Raspberry Pi? Wróci za ok. 1–2 minuty.")) return;
    apiPost("/api/reboot", {}, "Restartuję Raspberry Pi...");
  });

  document.getElementById("btn-hdmi-shot").addEventListener("click", function () {
    const img = document.getElementById("hdmi-shot-img");
    img.src = "/api/screenshot?t=" + Date.now();
    img.classList.remove("hidden");
    showToast("Pobieram realny podgląd HDMI...");
  });

  let lastDebugText = "";
  document.getElementById("btn-load-logs").addEventListener("click", function () {
    const box = document.getElementById("debug-logs-box");
    const copyBtn = document.getElementById("btn-copy-logs");
    box.textContent = "Pobieram logi...";
    box.classList.remove("hidden");
    fetch("/api/debug", { cache: "no-store" })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        lastDebugText = JSON.stringify(d, null, 2);
        box.textContent =
          "Wersja: " + d.version + " (" + d.commit + ") | Arch: " + d.arch + "\n" +
          "Usługi: dashboard=" + d.dashboard_service + " | kiosk=" + d.kiosk_service + "\n\n" +
          "--- XRANDR ---\n" + d.xrandr + "\n\n" +
          "--- KIOSK LOG ---\n" + d.kiosk_log + "\n\n" +
          "--- SYSTEM LOGS ---\n" + d.system_logs;
        copyBtn.classList.remove("hidden");
      })
      .catch(function () { box.textContent = "Błąd pobierania logów."; });
  });

  document.getElementById("btn-copy-logs").addEventListener("click", function () {
    if (!lastDebugText) return;
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(lastDebugText).then(function () { showToast("Skopiowano raport ✓"); });
      return;
    }
    const ta = document.createElement("textarea");
    ta.value = lastDebugText;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    try {
      document.execCommand("copy");
      showToast("Skopiowano raport ✓");
    } catch (_) {
      showToast("Zaznacz tekst ręcznie i skopiuj");
    }
    document.body.removeChild(ta);
  });

  $advancedDetails.addEventListener("toggle", function () {
    if ($advancedDetails.open) loadOtaStatus();
  });

  document.getElementById("btn-prev").addEventListener("click", function () {
    apiPost("/api/card/prev", {}, "Poprzednia fiszka");
  });

  document.getElementById("btn-next").addEventListener("click", function () {
    apiPost("/api/card/next", {}, "Następna fiszka");
  });

  document.getElementById("btn-toggle-hard").addEventListener("click", function () {
    const id = currentState && currentState.content && currentState.content.card && currentState.content.card.id;
    if (id) apiPost("/api/card/hard", { id: id }, "Zapisano ✓");
  });

  document.getElementById("btn-toggle-master").addEventListener("click", function () {
    const id = currentState && currentState.content && currentState.content.card && currentState.content.card.id;
    if (id) apiPost("/api/card/master", { id: id }, "Zapisano ✓");
  });

  document.getElementById("btn-layout-slides").addEventListener("click", function () {
    apiPost("/api/settings", { card_layout: "slides" }, "Układ: 2 slajdy ✓");
  });

  document.getElementById("btn-layout-single").addEventListener("click", function () {
    apiPost("/api/settings", { card_layout: "single" }, "Układ: 1 ekran ✓");
  });

  document.getElementById("btn-rot-180").addEventListener("click", function () {
    apiPost("/api/settings", { rotation_seconds: 180 }, "Zmiana co 3 min ✓");
  });

  document.getElementById("btn-rot-300").addEventListener("click", function () {
    apiPost("/api/settings", { rotation_seconds: 300 }, "Zmiana co 5 min ✓");
  });

  $planDay.addEventListener("change", function () {
    apiPost("/api/settings", { plan_day_override: $planDay.value }, "Zapisano dzień planu ✓");
  });

  function readPomoConfig() {
    return {
      task_name: document.getElementById("pomo-task").value,
      total_blocks: Number(document.getElementById("pomo-blocks").value) || 4,
      work_minutes: Number(document.getElementById("pomo-work").value) || 25,
      break_minutes: Number(document.getElementById("pomo-break").value) || 5,
    };
  }

  document.getElementById("btn-pomo-toggle").addEventListener("click", function () {
    apiPost("/api/pomodoro", Object.assign({ action: "toggle" }, readPomoConfig()), "Pomodoro zaktualizowane ✓");
  });

  document.getElementById("btn-pomo-reset").addEventListener("click", function () {
    apiPost("/api/pomodoro", { action: "reset_block" }, "Zresetowano blok ✓");
  });

  document.getElementById("btn-pomo-back").addEventListener("click", function () {
    apiPost("/api/pomodoro", { action: "step_back" }, "Cofnięto etap ✓");
  });

  document.getElementById("btn-pomo-stop").addEventListener("click", function () {
    apiPost("/api/pomodoro", { action: "stop" }, "Zakończono Pomodoro ✓");
  });

  document.getElementById("btn-note-show").addEventListener("click", function () {
    apiPost("/api/note", {
      title: document.getElementById("note-title").value,
      body: document.getElementById("note-body").value,
      show_now: true,
    }, "Wysłano notatkę na ekran ✓");
  });

  $simRes.addEventListener("change", resizeSimulator);
  window.addEventListener("resize", resizeSimulator);

  loadState();
  setInterval(loadState, 10000);
})();
