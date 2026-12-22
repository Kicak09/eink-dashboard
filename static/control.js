(function () {
  "use strict";

  let currentState = null;
  let simLoaded = false;
  let toastTimer = null;
  let stateFailCount = 0;
  let lastShotObjectUrl = null;
  let lastDebugText = "";

  const $versionMeta = document.querySelector('meta[name="app-version"]');
  const CLIENT_VERSION = ($versionMeta && $versionMeta.getAttribute("content")) || "";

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

  const $otaBox = document.getElementById("ota-status-box");
  const $chkAutoUpdate = document.getElementById("chk-auto-update");
  const $btnOtaUpdate = document.getElementById("btn-ota-update");
  const $btnOtaFull = document.getElementById("btn-ota-full");

  function showToast(msg) {
    $toast.textContent = msg;
    $toast.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () {
      $toast.classList.remove("show");
    }, 2400);
  }

  function fetchWithTimeout(url, options, timeoutMs) {
    const opts = Object.assign({}, options || {});
    if (typeof AbortController === "undefined") {
      return fetch(url, opts);
    }
    const ctrl = new AbortController();
    const timer = setTimeout(function () {
      ctrl.abort();
    }, timeoutMs || 10000);
    opts.signal = ctrl.signal;
    return fetch(url, opts).finally(function () {
      clearTimeout(timer);
    });
  }

  function readErrorDetail(resp) {
    const ct = (resp.headers.get("content-type") || "").toLowerCase();
    return resp.text().then(function (txt) {
      if (ct.indexOf("application/json") !== -1) {
        try {
          const parsed = JSON.parse(txt);
          if (parsed && parsed.error) return String(parsed.error);
          if (parsed && parsed.message) return String(parsed.message);
        } catch (_) {}
      }
      const clean = String(txt || "").replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").trim();
      return clean ? clean.slice(0, 140) : ("HTTP " + resp.status);
    }).catch(function () {
      return "HTTP " + resp.status;
    });
  }

  function parseJsonResponse(resp) {
    const ct = (resp.headers.get("content-type") || "").toLowerCase();
    if (!resp.ok) {
      return readErrorDetail(resp).then(function (detail) {
        const err = new Error(detail || ("HTTP " + resp.status));
        err.httpStatus = resp.status;
        err.detail = detail;
        throw err;
      });
    }
    if (ct.indexOf("application/json") === -1) {
      return resp.text().then(function (txt) {
        const snippet = String(txt || "").replace(/\s+/g, " ").trim().slice(0, 100);
        const err = new Error("Nieprawidłowa odpowiedź serwera (oczekiwano JSON)" + (snippet ? ": " + snippet : ""));
        err.httpStatus = resp.status;
        err.isParseError = true;
        throw err;
      });
    }
    return resp.json().catch(function (e) {
      const err = new Error("Błąd parsowania JSON: " + (e && e.message ? e.message : "uszkodzone dane"));
      err.httpStatus = resp.status;
      err.isParseError = true;
      throw err;
    });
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

  function apiPost(url, body, feedback) {
    return fetchWithTimeout(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {}),
    }, 10000)
      .then(parseJsonResponse)
      .then(function (data) {
        if (data && data.ok === false) {
          const msg = data.error || "Operacja nie powiodła się";
          showToast("Błąd: " + msg);
          return data;
        }
        if (data && data.state) applyState(data.state);
        else loadState();
        nudgePreview();
        if (feedback) showToast((data && data.message) || feedback);
        return data;
      })
      .catch(function (err) {
        const msg = err && err.name === "AbortError"
          ? "Przekroczono czas odpowiedzi serwera"
          : (err && err.message) || "Błąd połączenia z serwerem";
        showToast("Błąd: " + msg);
        return null;
      });
  }

  function applyState(state) {
    if (!state || typeof state !== "object") return;
    stateFailCount = 0;
    currentState = state;
    const c = state.content || {};
    const p = state.pomodoro || {};

    let subText = "";
    if (state.view === "flashcards" && c.card) {
      $statusMain.textContent = c.card.tytul || "Fiszka";
      const slideTxt = c.total_slides > 1 ? " · Slajd " + c.slide + "/" + c.total_slides : "";
      subText = "Fiszka " + c.index + "/" + c.total + slideTxt + " · Dzień " + state.plan_day + "/30";
    } else if (state.view === "pomodoro") {
      $statusMain.textContent = "Pomodoro: " + p.remaining_minutes + " min (" + (p.status === "paused" ? "pauza" : p.phase === "break" ? "przerwa" : "praca") + ")";
      subText = (p.task_name || "Sesja") + " · Blok " + p.block + "/" + p.total_blocks;
    } else {
      $statusMain.textContent = "Teraz: " + (state.header_label || "E-Ink");
      subText = (state.clock ? state.clock.time + " · " + state.clock.date : "") + " · Dzień " + state.plan_day + "/30";
    }

    if (state.version) {
      if (CLIENT_VERSION && CLIENT_VERSION !== state.version) {
        subText += " · ⚠ Nowa wersja serwera (" + state.version + ") — odśwież stronę";
      } else {
        subText += " · v" + state.version;
      }
    }
    $statusSub.textContent = subText;

    const isManual = state.mode !== "auto" || p.active;
    $btnReturn.classList.toggle("hidden", !isManual);

    document.querySelectorAll("[data-mode]").forEach(function (btn) {
      btn.classList.toggle("active", btn.getAttribute("data-mode") === state.mode && !p.active);
    });

    document.getElementById("btn-layout-slides").classList.toggle("active", state.card_layout !== "single");
    document.getElementById("btn-layout-single").classList.toggle("active", state.card_layout === "single");
    syncRotation(state);
    syncV26UI(state);

    $planDay.value = state.plan_day_override ? String(state.plan_day_override) : "auto";

    const btnHard = document.getElementById("btn-toggle-hard");
    const btnMaster = document.getElementById("btn-toggle-master");
    btnHard.classList.toggle("active", Boolean(c.is_hard));
    btnHard.textContent = c.is_hard ? "★ Trudna" : "☆ Trudna";
    btnMaster.classList.toggle("active", Boolean(c.is_mastered));
    btnMaster.textContent = c.is_mastered ? "✓ Umiem" : "○ Umiem";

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
    fetchWithTimeout("/api/state", { cache: "no-store" }, 8000)
      .then(parseJsonResponse)
      .then(applyState)
      .catch(function (err) {
        stateFailCount += 1;
        if (!currentState) {
          $statusMain.textContent = "Brak połączenia z ekranem";
        }
        const reason = err && err.httpStatus ? " (HTTP " + err.httpStatus + ")" : "";
        $statusSub.textContent = "⚠ Brak połączenia z serwerem" + reason + " (próba " + stateFailCount + ", ponawiam...)";
      });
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

  // ------------------------------------------------------------------
  // OTA status, polling & safe start
  // ------------------------------------------------------------------
  let otaPollTimer = null;
  let otaRunning = false;
  let otaInFlight = false;
  let otaSawRestartOrRunning = false;
  let otaStartedAt = 0;
  const OTA_TIMEOUT_MS = 180000;

  function setOtaButtonsDisabled(disabled) {
    if ($btnOtaUpdate) $btnOtaUpdate.disabled = disabled;
    if ($btnOtaFull) $btnOtaFull.disabled = disabled;
  }

  function stopOtaPolling() {
    if (otaPollTimer) {
      clearInterval(otaPollTimer);
      otaPollTimer = null;
    }
    otaRunning = false;
    otaSawRestartOrRunning = false;
    setOtaButtonsDisabled(false);
  }

  function loadOtaStatus() {
    if (otaInFlight) return;
    if (otaRunning && otaStartedAt && (Date.now() - otaStartedAt > OTA_TIMEOUT_MS)) {
      stopOtaPolling();
      $otaBox.textContent = "Przekroczono limit czasu OTA (180 s). Sprawdź logi systemu lub odśwież stronę.";
      showToast("Limit czasu aktualizacji OTA");
      return;
    }

    otaInFlight = true;
    fetchWithTimeout("/api/ota-status", { cache: "no-store" }, 10000)
      .then(parseJsonResponse)
      .then(function (d) {
        if (!d) return;
        $chkAutoUpdate.checked = Boolean(d.auto_update_on_boot);
        const st = d.status || {};
        const ver = d.version || "?";
        let text = "Wersja: " + ver + (st.step ? " · " + st.step : "");
        if (st.error) {
          text += " · BŁĄD: " + st.error;
        }
        if (st.state === "running") {
          otaSawRestartOrRunning = true;
        } else if (st.state === "error") {
          const logSnippet = d.log ? String(d.log).split("\n").slice(-5).join(" | ") : "";
          if (logSnippet) text += "\nLog: " + logSnippet;
          stopOtaPolling();
        } else if (st.state === "ok") {
          stopOtaPolling();
          loadState();
          nudgePreview();
        } else if (st.state === "idle" && otaRunning && otaSawRestartOrRunning) {
          text = "Wersja: " + ver + " · Serwer uruchomiony ponownie po aktualizacji.";
          stopOtaPolling();
          loadState();
          nudgePreview();
        }
        $otaBox.textContent = text;
      })
      .catch(function (err) {
        const status = err && err.httpStatus;
        const isTransientDisconnect = !status || status === 502 || status === 503 || status === 504 || (err && err.name === "AbortError");
        if (otaRunning && isTransientDisconnect) {
          otaSawRestartOrRunning = true;
          $otaBox.textContent = "Trwa restart serwera po aktualizacji... (czekam na powrót)";
        } else if (status === 404) {
          $otaBox.textContent = "Brak endpointu /api/ota-status (HTTP 404 — starsza wersja serwera?).";
          if (otaRunning) stopOtaPolling();
        } else if (status) {
          $otaBox.textContent = "Błąd sprawdzania statusu OTA (HTTP " + status + "): " + (err.detail || err.message || "");
          if (otaRunning) stopOtaPolling();
        } else {
          $otaBox.textContent = "Błąd połączenia przy sprawdzaniu statusu OTA: " + ((err && err.message) || "brak sieci");
        }
      })
      .finally(function () {
        otaInFlight = false;
      });
  }

  function startOta(full) {
    if (otaRunning) return;
    if (full && !confirm("Uruchomić pełną aktualizację wraz z usługami systemowymi? Potrwa ok. 1–2 min.")) return;
    otaRunning = true;
    otaSawRestartOrRunning = false;
    otaStartedAt = Date.now();
    setOtaButtonsDisabled(true);
    showToast("Uruchamiam aktualizację z GitHuba...");
    $otaBox.textContent = "Pobieram aktualizację z GitHuba...";

    fetchWithTimeout("/api/update", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ full: Boolean(full) }),
    }, 15000)
      .then(parseJsonResponse)
      .then(function (d) {
        if (!d || !d.ok) {
          const err = (d && d.error) || "Błąd uruchamiania aktualizacji";
          stopOtaPolling();
          $otaBox.textContent = "BŁĄD: " + err;
          showToast(err);
          return;
        }
        showToast(d.message || "Aktualizacja uruchomiona ✓");
        $otaBox.textContent = d.message || "Aktualizacja w toku...";
        if (otaPollTimer) clearInterval(otaPollTimer);
        otaPollTimer = setInterval(loadOtaStatus, 2500);
        loadOtaStatus();
      })
      .catch(function (err) {
        stopOtaPolling();
        const status = err && err.httpStatus;
        const msg = status === 404
          ? "Brak endpointu /api/update (HTTP 404 — starsza wersja serwera?)"
          : ((status ? "HTTP " + status + ": " : "") + ((err && err.message) || "Błąd połączenia"));
        $otaBox.textContent = "BŁĄD OTA: " + msg;
        showToast("Błąd OTA: " + msg);
      });
  }

  $btnOtaUpdate.addEventListener("click", function () { startOta(false); });
  $btnOtaFull.addEventListener("click", function () { startOta(true); });

  $chkAutoUpdate.addEventListener("change", function () {
    apiPost("/api/auto-update", { enabled: $chkAutoUpdate.checked }, $chkAutoUpdate.checked ? "Auto-aktualizacja włączona ✓" : "Auto-aktualizacja wyłączona");
  });

  document.getElementById("btn-reboot-pi").addEventListener("click", function () {
    if (!confirm("Zrestartować całe Raspberry Pi? Wróci za ok. 1–2 minuty.")) return;
    apiPost("/api/reboot", {}, "Restartuję Raspberry Pi...");
  });

  // ------------------------------------------------------------------
  // /api/screenshot with fetch + blob + onload/onerror + status
  // ------------------------------------------------------------------
  document.getElementById("btn-hdmi-shot").addEventListener("click", function () {
    const img = document.getElementById("hdmi-shot-img");
    const statusEl = document.getElementById("hdmi-shot-status");
    img.classList.add("hidden");
    statusEl.textContent = "Pobieram realny zrzut HDMI...";
    statusEl.style.color = "#374151";
    statusEl.classList.remove("hidden");
    showToast("Pobieram realny podgląd HDMI...");

    fetchWithTimeout("/api/screenshot?t=" + Date.now(), { cache: "no-store" }, 15000)
      .then(function (r) {
        const ct = (r.headers.get("content-type") || "").toLowerCase();
        if (!r.ok || ct.indexOf("image/") !== 0) {
          return readErrorDetail(r).then(function (detail) {
            const msg = r.status === 404
              ? "Brak zrzutu lub endpointu /api/screenshot (HTTP 404): " + detail
              : "Błąd zrzutu HDMI (HTTP " + r.status + "): " + detail;
            throw new Error(msg);
          });
        }
        return r.blob();
      })
      .then(function (blob) {
        if (lastShotObjectUrl) {
          URL.revokeObjectURL(lastShotObjectUrl);
          lastShotObjectUrl = null;
        }
        const url = URL.createObjectURL(blob);
        lastShotObjectUrl = url;
        img.onload = function () {
          statusEl.classList.add("hidden");
          img.classList.remove("hidden");
        };
        img.onerror = function () {
          img.classList.add("hidden");
          statusEl.textContent = "Nie udało się wyświetlić pobranego obrazu zrzutu HDMI.";
          statusEl.style.color = "#b91c1c";
          statusEl.classList.remove("hidden");
          showToast("Uszkodzony obraz zrzutu HDMI");
        };
        img.src = url;
      })
      .catch(function (err) {
        img.classList.add("hidden");
        const msg = err && err.name === "AbortError"
          ? "Przekroczono czas oczekiwania na zrzut HDMI (15 s)."
          : ((err && err.message) || "Nie udało się pobrać zrzutu HDMI.");
        statusEl.textContent = msg;
        statusEl.style.color = "#b91c1c";
        statusEl.classList.remove("hidden");
        showToast(msg);
      });
  });

  // ------------------------------------------------------------------
  // /api/debug with AbortController, explicit errors, full sections & clipboard fallback
  // ------------------------------------------------------------------
  document.getElementById("btn-load-logs").addEventListener("click", function () {
    const box = document.getElementById("debug-logs-box");
    const copyBtn = document.getElementById("btn-copy-logs");
    lastDebugText = "";
    copyBtn.classList.add("hidden");
    box.textContent = "Pobieram logi...";
    box.classList.remove("hidden");

    fetchWithTimeout("/api/debug", { cache: "no-store" }, 12000)
      .then(parseJsonResponse)
      .then(function (d) {
        lastDebugText = JSON.stringify(d, null, 2);
        box.textContent =
          "Wersja: " + (d.version || "?") + " (" + (d.commit || "?") + ") | Arch: " + (d.arch || "?") + " | Host: " + (d.hostname || "?") + "\n" +
          "Usługi: dashboard=" + (d.dashboard_service || "?") + " | kiosk=" + (d.kiosk_service || "?") + "\n\n" +
          "--- PROCESSES ---\n" + (d.processes || "(brak)") + "\n\n" +
          "--- XRANDR ---\n" + (d.xrandr || "(brak)") + "\n\n" +
          "--- OTA LOG ---\n" + (d.ota_log || "(brak)") + "\n\n" +
          "--- KIOSK LOG ---\n" + (d.kiosk_log || "(brak)") + "\n\n" +
          "--- SYSTEM LOGS ---\n" + (d.system_logs || "(brak)");
        copyBtn.classList.remove("hidden");
      })
      .catch(function (err) {
        lastDebugText = "";
        copyBtn.classList.add("hidden");
        const status = err && err.httpStatus;
        if (status === 404) {
          box.textContent = "Błąd pobierania logów (HTTP 404 — nieaktualna wersja serwera lub brak /api/debug): " + (err.detail || "");
        } else if (status) {
          box.textContent = "Błąd pobierania logów (HTTP " + status + "): " + (err.detail || err.message || "");
        } else if (err && err.name === "AbortError") {
          box.textContent = "Błąd pobierania logów: przekroczono czas odpowiedzi (12 s).";
        } else {
          box.textContent = "Błąd pobierania logów: " + ((err && err.message) || "błąd połączenia");
        }
      });
  });

  function copyWithTextareaFallback(text) {
    try {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.setAttribute("readonly", "");
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      const ok = document.execCommand("copy");
      document.body.removeChild(ta);
      showToast(ok ? "Skopiowano raport ✓" : "Nie udało się skopiować raportu");
    } catch (_) {
      showToast("Nie udało się skopiować raportu");
    }
  }

  document.getElementById("btn-copy-logs").addEventListener("click", function () {
    if (!lastDebugText) return;
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(lastDebugText)
        .then(function () { showToast("Skopiowano raport ✓"); })
        .catch(function () { copyWithTextareaFallback(lastDebugText); });
    } else {
      copyWithTextareaFallback(lastDebugText);
    }
  });

  // Single deduplicated toggle handler for advanced settings (simulator + OTA status)
  $advancedDetails.addEventListener("toggle", function () {
    if ($advancedDetails.open) {
      if (!simLoaded) {
        simLoaded = true;
        $simFrame.src = "/";
      }
      setTimeout(resizeSimulator, 60);
      loadOtaStatus();
    }
  });

  document.getElementById("btn-prev").addEventListener("click", function () {
    apiPost("/api/card/prev", {}, "Poprzednia fiszka");
  });

  const $btnSlide = document.getElementById("btn-next-slide");
  if ($btnSlide) {
    $btnSlide.addEventListener("click", function () {
      apiPost("/api/slide", { delta: 1 }, "Przełączono slajd ✓");
    });
  }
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
    apiPost("/api/settings", { card_layout: "slides" }, "Układ: 3 slajdy ✓");
  });

  document.getElementById("btn-layout-single").addEventListener("click", function () {
    apiPost("/api/settings", { card_layout: "single" }, "Układ: 1 ekran ✓");
  });

  // ------------------------------------------------------------------
  // Flashcard rotation: any typed number of minutes (limits match scheduler.py)
  // ------------------------------------------------------------------
  const ROTATION_MIN_SEC = 30;
  const ROTATION_MAX_SEC = 1800;
  const $rotForm = document.getElementById("form-rotation");
  const $rotInput = document.getElementById("inp-rotation-min");
  const $rotHint = document.getElementById("rotation-hint");
  let rotationDirty = false;
  let rotationSaving = false;

  function formatMinutes(seconds) {
    return String(Math.round((seconds / 60) * 100) / 100).replace(".", ",");
  }

  function formatDuration(seconds) {
    const total = Math.round(seconds);
    const m = Math.floor(total / 60);
    const s = total % 60;
    return [m ? m + " min" : "", s ? s + " s" : ""].filter(Boolean).join(" ");
  }

  function parseRotationSeconds(text) {
    // Accepts "7", "2,5", "2.5 min", "7 minut" and "2:30"
    const clean = String(text).toLowerCase().replace(/\s+/g, "").replace(/(m|min|minut|minuty|minuta)\.?$/, "").replace(/[.,]$/, "");
    let seconds = null;
    const clock = clean.match(/^(\d+):([0-5]\d)$/);
    if (clock) {
      seconds = Number(clock[1]) * 60 + Number(clock[2]);
    } else if (/^\d+([.,]\d+)?$/.test(clean)) {
      seconds = Math.round(Number(clean.replace(",", ".")) * 60);
    }
    return seconds !== null && seconds >= ROTATION_MIN_SEC && seconds <= ROTATION_MAX_SEC ? seconds : null;
  }

  function setRotationHint(text, isError) {
    $rotHint.classList.toggle("field-error", Boolean(isError));
    $rotInput.setAttribute("aria-invalid", isError ? "true" : "false");
    if ($rotHint.textContent !== text) $rotHint.textContent = text;
  }

  function currentRotationText() {
    return currentState ? " Nadal: co " + formatDuration(currentState.rotation_seconds) + "." : "";
  }

  function describeRotation(state) {
    const rot = state.rotation_seconds;
    let text = "Teraz: co " + formatDuration(rot) + ".";
    if (state.card_layout !== "single") {
      const own = state.slide_durations || [];
      if (own.length === 3 && own.every(function (x) { return x > 0; })) {
        const sum = own[0] + own[1] + own[2];
        text += " Slajdy mają własne czasy (" + own.join(" + ") + " s, zmienisz w Opcjonalnych ustawieniach)";
        text += sum > rot ? " i nie wszystkie zdążą się pokazać." : ".";
      } else {
        text += " Każdy z 3 slajdów: ok. " + formatDuration(rot / 3) + ".";
      }
    }
    return text + " Możesz wpisać od " + formatMinutes(ROTATION_MIN_SEC) + " do " + formatMinutes(ROTATION_MAX_SEC) + " min.";
  }

  function syncRotation(state) {
    // Background polling must not wipe a number the user is still typing
    if (rotationDirty || !state) return;
    $rotInput.value = formatMinutes(state.rotation_seconds);
    setRotationHint(describeRotation(state));
  }

  $rotInput.addEventListener("focus", function () {
    $rotInput.select();
  });

  $rotInput.addEventListener("input", function () {
    rotationDirty = true;
    setRotationHint("Jeszcze nie zapisane, naciśnij „Ustaw”." + currentRotationText());
  });

  $rotInput.addEventListener("keydown", function (ev) {
    if (ev.key !== "Escape") return;
    rotationDirty = false;
    syncRotation(currentState);
  });

  $rotForm.addEventListener("submit", function (ev) {
    ev.preventDefault();
    if (rotationSaving) return;
    const seconds = parseRotationSeconds($rotInput.value);
    if (seconds === null) {
      $toast.classList.remove("show");
      rotationDirty = true;
      setRotationHint("Wpisz liczbę minut od " + formatMinutes(ROTATION_MIN_SEC) + " do " + formatMinutes(ROTATION_MAX_SEC) + ", np. 7 albo 2,5." + currentRotationText(), true);
      $rotInput.focus();
      return;
    }
    if (currentState && seconds === currentState.rotation_seconds) {
      // Re-sending the same value would needlessly restart the current card on screen
      rotationDirty = false;
      syncRotation(currentState);
      showToast("Już ustawione: co " + formatDuration(seconds));
      return;
    }
    const sentText = $rotInput.value;
    rotationDirty = true;
    rotationSaving = true;
    setRotationHint("Zapisuję...");
    apiPost("/api/settings", { rotation_seconds: seconds }, "Zmiana co " + formatDuration(seconds) + " ✓").then(function (data) {
      rotationSaving = false;
      if ($rotInput.value !== sentText) return;
      if (!data || !data.ok) {
        setRotationHint("Nie udało się potwierdzić zapisu. Spróbuj ponownie." + currentRotationText(), true);
        return;
      }
      rotationDirty = false;
      syncRotation(currentState);
      // Closes the phone keyboard while keeping keyboard/screen-reader position
      document.getElementById("btn-rotation-save").focus();
    });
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

  // --- v2.6 Optional Features ---
  // Tracks unsaved edits so background polling fills a form with saved values
  // but never overwrites what the user is changing.
  function trackEdits(sectionId) {
    var guard = { dirty: false, revision: 0 };
    function mark() {
      guard.dirty = true;
      guard.revision += 1;
    }
    var section = document.getElementById(sectionId);
    section.addEventListener("input", mark);
    section.addEventListener("change", mark);
    guard.savedAt = function (revision) {
      if (guard.revision !== revision) return;
      guard.dirty = false;
      syncV26UI(currentState);
    };
    return guard;
  }

  function requireLoadedState() {
    if (currentState) return true;
    showToast("Poczekaj na połączenie z ekranem, nic nie zapisano");
    return false;
  }

  function bindV26() {
    var btnPause = document.getElementById("btn-pause-15");
    if (btnPause) {
      btnPause.addEventListener("click", function () {
        var isPaused = btnPause.dataset.paused === "1";
        apiPost("/api/pause", { minutes: isPaused ? 0 : 15 }, isPaused ? "Wznowiono rotację ✓" : "Zatrzymano na 15 min ✓");
      });
    }

    var btnGuest = document.getElementById("btn-guest-60");
    if (btnGuest) {
      btnGuest.addEventListener("click", function () {
        var isGuest = btnGuest.dataset.guest === "1";
        apiPost("/api/guest", { enabled: !isGuest, minutes: 60 }, isGuest ? "Wyłączono Tryb Goście ✓" : "Tryb Goście (1 h) ✓");
      });
    }

    var btnSaveLib = document.getElementById("btn-note-save-lib");
    if (btnSaveLib) {
      btnSaveLib.addEventListener("click", function () {
        var t = document.getElementById("note-title").value.trim();
        var b = document.getElementById("note-body").value.trim();
        if (!t && !b) return;
        apiPost("/api/notes-lib", { title: t || "Notatka", body: b }, "Zapisano w bibliotece ✓");
      });
    }

    var btnPrioSave = document.getElementById("btn-prio-save");
    var btnPrioShow = document.getElementById("btn-prio-show");
    function sendPriorities(showNow) {
      if (!requireLoadedState()) return;
      var revision = prioritiesEdits.revision;
      prioritiesEdits.dirty = true;
      var items = [0, 1, 2].map(function (i) {
        return {
          text: (document.getElementById("prio-text-" + i).value || "").trim(),
          done: !!document.getElementById("prio-done-" + i).checked,
        };
      });
      var rotMin = parseInt(document.getElementById("prio-rotate-min").value || "0", 10) || 0;
      apiPost("/api/settings", { priorities_rotate_min: rotMin }, "").then(function (saved) {
        if (!saved || !saved.ok) return null;
        return apiPost("/api/priorities", { items: items, show_now: !!showNow }, showNow ? "Wysłano priorytety na ekran ✓" : "Zapisano priorytety ✓");
      }).then(function (data) {
        if (data && data.ok) prioritiesEdits.savedAt(revision);
      });
    }
    if (btnPrioSave) btnPrioSave.addEventListener("click", function () { sendPriorities(false); });
    if (btnPrioShow) btnPrioShow.addEventListener("click", function () { sendPriorities(true); });

    var btnCcAdd = document.getElementById("btn-cc-add");
    if (btnCcAdd) {
      btnCcAdd.addEventListener("click", function () {
        var payload = {
          tytul: document.getElementById("cc-tytul").value.trim(),
          dzial: document.getElementById("cc-dzial").value.trim() || "Własne",
          czas_skrot: document.getElementById("cc-czas").value.trim(),
          icd11: document.getElementById("cc-icd11").value.trim(),
          obraz: document.getElementById("cc-obraz").value.trim(),
          odroznic: document.getElementById("cc-odroznic").value.trim(),
          pulapki: document.getElementById("cc-pulapki").value.trim(),
        };
        if (!payload.tytul) {
          showToast("Podaj tytuł fiszki");
          return;
        }
        apiPost("/api/custom-cards", payload, "Dodano własną fiszkę ✓");
        document.getElementById("cc-tytul").value = "";
        document.getElementById("cc-obraz").value = "";
        document.getElementById("cc-odroznic").value = "";
        document.getElementById("cc-pulapki").value = "";
      });
    }

    var fsMap = { "btn-fs-90": 0.9, "btn-fs-100": 1.0, "btn-fs-110": 1.1 };
    Object.keys(fsMap).forEach(function (id) {
      var el = document.getElementById(id);
      if (el) el.addEventListener("click", function () {
        apiPost("/api/settings", { font_scale: fsMap[id] }, "Skala czcionki zaktualizowana ✓");
      });
    });

    var btnLand = document.getElementById("btn-ori-land");
    if (btnLand) btnLand.addEventListener("click", function () {
      apiPost("/api/settings", { orientation: "landscape" }, "Orientacja: poziom ✓");
    });
    var btnPort = document.getElementById("btn-ori-port");
    if (btnPort) btnPort.addEventListener("click", function () {
      apiPost("/api/settings", { orientation: "portrait" }, "Orientacja: pion ✓");
    });

    var btnNextQ = document.getElementById("btn-next-quote");
    if (btnNextQ) btnNextQ.addEventListener("click", function () {
      apiPost("/api/quote/next", { delta: 1 }, "Zmieniono werset nocny ✓");
    });

    var btnSaveV26 = document.getElementById("btn-save-v26");
    if (btnSaveV26) {
      btnSaveV26.addEventListener("click", function () {
        if (!requireLoadedState()) return;
        var revision = optionalEdits.revision;
        optionalEdits.dirty = true;
        var restDays = [];
        document.querySelectorAll(".chk-rest-day").forEach(function (chk) {
          if (chk.checked) restDays.push(parseInt(chk.value, 10));
        });
        var enabledCats = [];
        document.querySelectorAll(".chk-cat-filter").forEach(function (chk) {
          if (chk.checked) enabledCats.push(chk.value);
        });
        var payload = {
          hide_legend: !!document.getElementById("chk-hide-legend").checked,
          night_invert: !!document.getElementById("chk-night-invert").checked,
          auto_flash_every: parseInt(document.getElementById("inp-auto-flash").value || "0", 10) || 0,
          slide_durations: [
            parseInt(document.getElementById("inp-sd-0").value || "0", 10) || 0,
            parseInt(document.getElementById("inp-sd-1").value || "0", 10) || 0,
            parseInt(document.getElementById("inp-sd-2").value || "0", 10) || 0,
          ],
          schedule: {
            gospel_start: parseInt(document.getElementById("sch-gs").value || "8", 10),
            gospel_end: parseInt(document.getElementById("sch-ge").value || "9", 10),
            psalm_start: parseInt(document.getElementById("sch-ps").value || "23", 10),
            psalm_end: parseInt(document.getElementById("sch-pe").value || "24", 10),
            night_start: parseInt(document.getElementById("sch-ns").value || "0", 10),
            night_end: parseInt(document.getElementById("sch-ne").value || "8", 10),
          },
          rest_days: restDays,
          enabled_categories: enabledCats,
          countdown_enabled: !!document.getElementById("chk-cd-enabled").checked,
          countdown_label: (document.getElementById("inp-cd-label").value || "Egzamin").trim(),
          countdown_date: (document.getElementById("inp-cd-date").value || "").trim(),
        };
        apiPost("/api/settings", payload, "Zapisano ustawienia ✓").then(function (data) {
          if (data && data.ok) optionalEdits.savedAt(revision);
        });
      });
    }
  }

  function syncV26UI(state) {
    if (!state) return;
    var btnPause = document.getElementById("btn-pause-15");
    if (btnPause) {
      btnPause.dataset.paused = state.paused ? "1" : "0";
      btnPause.textContent = state.paused ? "▶ Wznów rotację" : "⏸ Pauza 15 min";
      btnPause.classList.toggle("active", !!state.paused);
    }
    var btnGuest = document.getElementById("btn-guest-60");
    if (btnGuest) {
      var isG = state.mode === "guest";
      btnGuest.dataset.guest = isG ? "1" : "0";
      btnGuest.textContent = isG ? "↩ Zakończ Tryb Goście" : "🌿 Tryb Goście (1 h)";
      btnGuest.classList.toggle("active", isG);
    }

    var notesBox = document.getElementById("notes-lib-list");
    if (notesBox && Array.isArray(state.notes_lib)) {
      var key = state.notes_lib.map(function (n) { return n.id + ":" + n.title; }).join("|");
      if (notesBox.dataset.key !== key) {
        notesBox.dataset.key = key;
        notesBox.innerHTML = "";
        state.notes_lib.forEach(function (n) {
          var row = document.createElement("div");
          row.style.cssText = "display:flex;gap:6px;align-items:center;";
          var b = document.createElement("button");
          b.className = "btn";
          b.style.flex = "1";
          b.textContent = n.title;
          b.addEventListener("click", function () {
            document.getElementById("note-title").value = n.title;
            document.getElementById("note-body").value = n.body;
            apiPost("/api/note", { title: n.title, body: n.body, show_now: true }, "Pokazano notatkę ✓");
          });
          var del = document.createElement("button");
          del.className = "btn";
          del.textContent = "✕";
          del.addEventListener("click", function () {
            fetch("/api/notes-lib/" + encodeURIComponent(n.id), { method: "DELETE" }).then(loadState);
          });
          row.appendChild(b);
          row.appendChild(del);
          notesBox.appendChild(row);
        });
      }
    }

    if (!prioritiesEdits.dirty) {
      (state.priorities || []).slice(0, 3).forEach(function (item, i) {
        document.getElementById("prio-text-" + i).value = item.text || "";
        document.getElementById("prio-done-" + i).checked = !!item.done;
      });
      document.getElementById("prio-rotate-min").value = state.priorities_rotate_min || 0;
    }

    if (optionalEdits.dirty) return;
    document.getElementById("chk-hide-legend").checked = !!state.hide_legend;
    document.getElementById("chk-night-invert").checked = !!state.night_invert;
    document.getElementById("inp-auto-flash").value = state.auto_flash_every || 0;
    (state.slide_durations || []).forEach(function (sec, i) {
      document.getElementById("inp-sd-" + i).value = sec;
    });
    var sched = state.schedule || {};
    var schedFields = {
      "sch-gs": "gospel_start", "sch-ge": "gospel_end",
      "sch-ps": "psalm_start", "sch-pe": "psalm_end",
      "sch-ns": "night_start", "sch-ne": "night_end",
    };
    Object.keys(schedFields).forEach(function (id) {
      var hour = sched[schedFields[id]];
      if (typeof hour === "number") document.getElementById(id).value = hour;
    });
    document.querySelectorAll(".chk-rest-day").forEach(function (chk) {
      chk.checked = (state.rest_days || []).indexOf(Number(chk.value)) !== -1;
    });
    var cd = state.countdown_settings || {};
    document.getElementById("chk-cd-enabled").checked = !!cd.enabled;
    document.getElementById("inp-cd-label").value = cd.label || "Egzamin";
    document.getElementById("inp-cd-date").value = cd.date || "";

    var catsBox = document.getElementById("cats-filter-box");
    if (catsBox && Array.isArray(state.all_categories)) {
      var enabled = Array.isArray(state.enabled_categories) ? state.enabled_categories : [];
      var ckey = state.all_categories.join("|") + "::" + enabled.join("|");
      if (catsBox.dataset.key !== ckey) {
        catsBox.dataset.key = ckey;
        catsBox.innerHTML = "";
        state.all_categories.forEach(function (cat) {
          var lbl = document.createElement("label");
          lbl.style.cssText = "display:flex;gap:8px;align-items:center;";
          var inp = document.createElement("input");
          inp.type = "checkbox";
          inp.className = "chk-cat-filter";
          inp.value = cat;
          inp.checked = enabled.indexOf(cat) !== -1;
          inp.style.cssText = "width:16px;height:16px;min-height:auto;";
          lbl.appendChild(inp);
          lbl.appendChild(document.createTextNode(cat));
          catsBox.appendChild(lbl);
        });
      }
    }
  }

  var optionalEdits = trackEdits("optional-details");
  var prioritiesEdits = trackEdits("priorities-details");
  bindV26();

})();
