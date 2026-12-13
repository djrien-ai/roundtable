(() => {
  "use strict";

  const state = {
    ws: null,
    connected: false,
    isBusy: false,
    activeSpeaker: null,
    messageCount: 0,
    reconnectTimer: null,
    userPulseTimer: null,
    sessionStart: Date.now(),
  };

  // DOM-referenties
  const connectionDot = document.getElementById("connectionDot");
  const connectionLabel = document.getElementById("connectionLabel");
  const meetingTimer = document.getElementById("meetingTimer");
  const panelModeBadge = document.getElementById("panelModeBadge");
  const cavemanPill = document.getElementById("cavemanPill");
  const cavemanRulesList = document.getElementById("cavemanRulesList");
  const resetBtn = document.getElementById("resetBtn");

  const transcriptFeed = document.getElementById("transcriptFeed");
  const emptyState = document.getElementById("emptyState");
  const messageCountEl = document.getElementById("messageCount");
  const activeBanner = document.getElementById("activeBanner");
  const activeBannerText = document.getElementById("activeBannerText");

  const messageForm = document.getElementById("messageForm");
  const messageInput = document.getElementById("messageInput");
  const sendBtn = document.getElementById("sendBtn");

  const turnButtons = [
    document.getElementById("btnTurnGemini"),
    document.getElementById("btnTurnClaude"),
    document.getElementById("btnTurnRound"),
  ];

  const participantCards = {
    user: document.getElementById("card-user"),
    gemini: document.getElementById("card-gemini"),
    claude: document.getElementById("card-claude"),
  };

  const toastContainer = document.getElementById("toastContainer");

  // ---------- Meeting timer ----------
  function startTimer() {
    setInterval(() => {
      const elapsedSec = Math.floor((Date.now() - state.sessionStart) / 1000);
      const mins = String(Math.floor(elapsedSec / 60)).padStart(2, "0");
      const secs = String(elapsedSec % 60).padStart(2, "0");
      meetingTimer.textContent = `${mins}:${secs}`;
    }, 1000);
  }

  // ---------- Toasts ----------
  function showToast(message, variant = "info") {
    const toast = document.createElement("div");
    toast.className = `toast ${variant}`;
    toast.textContent = message;
    toastContainer.appendChild(toast);

    setTimeout(() => {
      toast.style.opacity = "0";
      toast.style.transform = "translateY(-4px)";
      toast.style.transition = "opacity 0.2s ease, transform 0.2s ease";
      setTimeout(() => toast.remove(), 220);
    }, 3400);
  }

  // ---------- UI status updates ----------
  function setConnectionStatus(status) {
    state.connected = status === "connected";
    connectionDot.classList.remove("connected", "disconnected");

    if (status === "connected") {
      connectionDot.classList.add("connected");
      connectionLabel.textContent = "Verbonden";
    } else if (status === "disconnected") {
      connectionDot.classList.add("disconnected");
      connectionLabel.textContent = "Verbinding verbroken";
    } else {
      connectionLabel.textContent = "Verbinden...";
    }

    syncControls();
  }

  function syncControls() {
    const disableTurns = !state.connected || state.isBusy;
    turnButtons.forEach((btn) => {
      btn.disabled = disableTurns;
    });
    sendBtn.disabled = !state.connected;
    resetBtn.disabled = !state.connected || state.isBusy;
  }

  function setActiveSpeaker(speakerId, speakerName) {
    state.activeSpeaker = speakerId;

    Object.entries(participantCards).forEach(([id, card]) => {
      if (!card) return;
      const isSpeaking = id === speakerId;
      card.classList.toggle("is-speaking", isSpeaking);
      const statusText = card.querySelector(".status-text");
      if (statusText) {
        if (isSpeaking) {
          statusText.textContent = "Aan het woord";
        } else {
          statusText.textContent = id === "user" ? "Gereed" : "Luistert";
        }
      }
    });

    activeBanner.classList.remove("gemini", "claude");
    if (speakerId === "gemini" || speakerId === "claude") {
      const label = speakerName || (speakerId === "gemini" ? "Gemini" : "Claude");
      activeBanner.classList.add(speakerId);
      activeBannerText.textContent = `${label} is aan het woord (Caveman-modus)...`;
      activeBanner.classList.remove("hidden");
    } else {
      activeBanner.classList.add("hidden");
    }
  }

  function pulseUserSpeaking(durationMs = 900) {
    if (state.activeSpeaker && state.activeSpeaker !== "user") {
      return;
    }
    if (state.userPulseTimer) {
      clearTimeout(state.userPulseTimer);
    }

    const userCard = participantCards.user;
    if (!userCard) return;

    userCard.classList.add("is-speaking");
    const statusText = userCard.querySelector(".status-text");
    if (statusText) statusText.textContent = "Aan het woord";

    state.userPulseTimer = setTimeout(() => {
      if (state.activeSpeaker !== "user") {
        userCard.classList.remove("is-speaking");
        if (statusText) statusText.textContent = "Gereed";
      }
    }, durationMs);
  }

  function updatePanelMode(panelMode, participants) {
    panelModeBadge.classList.remove("live");
    if (panelMode === "live") {
      panelModeBadge.textContent = "Live API-modus";
      panelModeBadge.classList.add("live");
    } else if (panelMode === "hybrid") {
      panelModeBadge.textContent = "Hybride modus";
      panelModeBadge.classList.add("live");
    } else {
      panelModeBadge.textContent = "Simulatiemodus";
    }

    if (Array.isArray(participants)) {
      participants.forEach((p) => {
        const badge = document.getElementById(`mode-${p.id}`);
        if (!badge) return;
        const isLive = p.mode === "live";
        badge.textContent = isLive ? "Live" : "Simulatie";
        badge.classList.toggle("tag-live", isLive);
        badge.classList.toggle("tag-mock", !isLive);
      });
    }
  }

  function updateMessageCount() {
    const label = state.messageCount === 1 ? "1 bericht" : `${state.messageCount} berichten`;
    messageCountEl.textContent = label;
    emptyState.classList.toggle("hidden", state.messageCount > 0);
  }

  function createMessageElement(entry) {
    const row = document.createElement("article");
    row.className = "message-row";
    row.dataset.speaker = entry.speaker;
    row.dataset.entryId = entry.id;

    const avatar = document.createElement("div");
    avatar.className = `msg-avatar ${entry.speaker}`;
    avatar.textContent =
      entry.speaker === "user" ? "JIJ" : entry.speaker === "gemini" ? "G" : "C";

    const body = document.createElement("div");
    body.className = "msg-body";

    const meta = document.createElement("div");
    meta.className = "msg-meta";

    const speaker = document.createElement("span");
    speaker.className = "msg-speaker";
    speaker.textContent = entry.speaker_name;

    const role = document.createElement("span");
    role.className = "msg-role";
    role.textContent = entry.role;

    meta.append(speaker, role);

    if (entry.speaker !== "user") {
      const modeTag = document.createElement("span");
      modeTag.className = "msg-mode";
      modeTag.textContent = entry.mode === "live" ? "Live" : "Simulatie";
      meta.appendChild(modeTag);
    }

    const time = document.createElement("span");
    time.className = "msg-time";
    time.textContent = entry.time_display || "";
    meta.appendChild(time);

    const text = document.createElement("p");
    text.className = "msg-text";
    text.textContent = entry.text;

    body.append(meta, text);
    row.append(avatar, body);
    return row;
  }

  function appendMessage(entry) {
    const element = createMessageElement(entry);
    transcriptFeed.appendChild(element);
    state.messageCount += 1;
    updateMessageCount();
    transcriptFeed.scrollTop = transcriptFeed.scrollHeight;
  }

  function renderFullTimeline(timeline) {
    transcriptFeed.querySelectorAll(".message-row").forEach((el) => el.remove());
    state.messageCount = 0;

    if (Array.isArray(timeline)) {
      timeline.forEach((entry) => {
        transcriptFeed.appendChild(createMessageElement(entry));
        state.messageCount += 1;
      });
    }

    updateMessageCount();
    transcriptFeed.scrollTop = transcriptFeed.scrollHeight;
  }

  // ---------- WebSocket communicatie ----------
  function sendPayload(payload) {
    if (!state.ws || state.ws.readyState !== WebSocket.OPEN) {
      showToast("Niet verbonden met de server.", "error");
      return false;
    }
    state.ws.send(JSON.stringify(payload));
    return true;
  }

  function connectWebSocket() {
    if (state.reconnectTimer) {
      clearTimeout(state.reconnectTimer);
      state.reconnectTimer = null;
    }

    const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    const wsUrl = `${protocol}//${window.location.host}/ws`;
    setConnectionStatus("connecting");

    const ws = new WebSocket(wsUrl);
    state.ws = ws;

    ws.addEventListener("open", () => {
      setConnectionStatus("connected");
    });

    ws.addEventListener("message", (event) => {
      let data;
      try {
        data = JSON.parse(event.data);
      } catch {
        return;
      }

      handleServerEvent(data);
    });

    ws.addEventListener("close", () => {
      state.isBusy = false;
      setActiveSpeaker(null);
      setConnectionStatus("disconnected");
      state.reconnectTimer = setTimeout(connectWebSocket, 2200);
    });

    ws.addEventListener("error", () => {
      ws.close();
    });
  }

  function handleServerEvent(data) {
    switch (data.type) {
      case "state_sync":
        state.isBusy = Boolean(data.is_busy);
        updatePanelMode(data.panel_mode, data.participants);
        if (Array.isArray(data.caveman_rules) && data.caveman_rules.length > 0) {
          cavemanRulesList.innerHTML = "";
          data.caveman_rules.forEach((rule) => {
            const li = document.createElement("li");
            li.textContent = rule;
            cavemanRulesList.appendChild(li);
          });
        }
        renderFullTimeline(data.timeline);
        setActiveSpeaker(data.active_speaker);
        syncControls();
        break;

      case "message":
        if (data.entry) {
          appendMessage(data.entry);
        }
        break;

      case "speaker_state":
        state.isBusy = Boolean(data.is_busy);
        setActiveSpeaker(data.speaker || null, data.speaker_name);
        syncControls();
        break;

      case "speaker_pulse":
        if (data.speaker === "user") {
          pulseUserSpeaking(data.duration_ms || 900);
        }
        break;

      case "notice":
        showToast(data.message || "Melding", data.level || "info");
        break;

      case "error":
        showToast(data.message || "Er trad een fout op.", "error");
        break;

      default:
        break;
    }
  }

  // ---------- Interacties ----------
  function autoResizeInput() {
    messageInput.style.height = "auto";
    messageInput.style.height = `${Math.min(messageInput.scrollHeight, 120)}px`;
  }

  function submitUserMessage(textOverride = null) {
    const text = (textOverride !== null ? textOverride : messageInput.value).trim();
    if (!text) return;

    const sent = sendPayload({ action: "user_message", text });
    if (sent) {
      messageInput.value = "";
      autoResizeInput();
      messageInput.focus();
    }
  }

  messageForm.addEventListener("submit", (event) => {
    event.preventDefault();
    submitUserMessage();
  });

  messageInput.addEventListener("input", autoResizeInput);

  messageInput.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      submitUserMessage();
    }
  });

  turnButtons.forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.dataset.target;
      if (!target || state.isBusy) return;

      // Als de gebruiker nog tekst heeft staan in het invoerveld, stuur die eerst mee
      // zodat de agent direct op het nieuwe bericht reageert.
      const pendingText = messageInput.value.trim();
      if (pendingText) {
        submitUserMessage(pendingText);
      }

      sendPayload({ action: "request_turn", target });
    });
  });

  document.querySelectorAll(".starter-chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      const prompt = chip.dataset.prompt;
      if (!prompt) return;
      submitUserMessage(prompt);
    });
  });

  resetBtn.addEventListener("click", () => {
    if (state.isBusy) return;
    sendPayload({ action: "reset" });
  });

  cavemanPill.addEventListener("click", () => {
    const isOpen = cavemanPill.classList.toggle("open");
    cavemanPill.setAttribute("aria-expanded", String(isOpen));
  });

  document.addEventListener("click", (event) => {
    if (!cavemanPill.contains(event.target)) {
      cavemanPill.classList.remove("open");
      cavemanPill.setAttribute("aria-expanded", "false");
    }
  });

  // Start applicatie
  startTimer();
  connectWebSocket();
})();
