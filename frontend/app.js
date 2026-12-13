(() => {
  "use strict";

  const THEME_KEY = "roundtable_theme";
  const TTS_RATE_KEY = "roundtable_tts_rate";

  const state = {
    ws: null,
    connected: false,
    isBusy: false,
    activeSpeaker: null,
    activePhase: null,
    messageCount: 0,
    unreadCount: 0,
    chatOpen: true,
    cameraOn: true,
    ttsMuted: false,
    speechRate: Number(localStorage.getItem(TTS_RATE_KEY) || "1.05") || 1.05,
    voices: [],
    selectedVoices: {
      gemini: null,
      claude: null,
    },
    currentSpeechTurnId: null,
    speechWatchdog: null,
    recognition: null,
    isListening: false,
    reconnectTimer: null,
    userPulseTimer: null,
    sessionStart: Date.now(),
    settings: {},
  };

  // Initialiseer geanimeerde avatar-stage
  const avatarStage = new window.RoundtableAvatarStage();

  // DOM-referenties
  const connectionDot = document.getElementById("connectionDot");
  const connectionLabel = document.getElementById("connectionLabel");
  const meetingTimer = document.getElementById("meetingTimer");
  const panelModeBadge = document.getElementById("panelModeBadge");
  const avatarModeBadge = document.getElementById("avatarModeBadge");
  const cavemanPill = document.getElementById("cavemanPill");
  const cavemanRulesList = document.getElementById("cavemanRulesList");

  const themeToggleBtn = document.getElementById("themeToggleBtn");
  const themeLabel = document.getElementById("themeLabel");

  const chatSidebar = document.getElementById("chatSidebar");
  const btnToggleChat = document.getElementById("btnToggleChat");
  const btnCloseChat = document.getElementById("btnCloseChat");
  const chatUnreadBadge = document.getElementById("chatUnreadBadge");

  const transcriptFeed = document.getElementById("transcriptFeed");
  const emptyState = document.getElementById("emptyState");
  const messageCountEl = document.getElementById("messageCount");
  const activeBanner = document.getElementById("activeBanner");
  const activeBannerText = document.getElementById("activeBannerText");

  const messageForm = document.getElementById("messageForm");
  const messageInput = document.getElementById("messageInput");
  const sendBtn = document.getElementById("sendBtn");

  const btnMic = document.getElementById("btnMic");
  const btnCamera = document.getElementById("btnCamera");
  const btnTtsMute = document.getElementById("btnTtsMute");
  const btnSettings = document.getElementById("btnSettings");
  const resetBtn = document.getElementById("resetBtn");

  const sttBanner = document.getElementById("sttBanner");
  const sttBannerText = document.getElementById("sttBannerText");
  const cameraOffOverlay = document.getElementById("cameraOffOverlay");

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

  const tileCaptions = {
    user: document.getElementById("caption-user"),
    gemini: document.getElementById("caption-gemini"),
    claude: document.getElementById("caption-claude"),
  };

  // Instellingen modal referenties
  const settingsModal = document.getElementById("settingsModal");
  const settingsForm = document.getElementById("settingsForm");
  const btnCloseSettings = document.getElementById("btnCloseSettings");
  const btnCancelSettings = document.getElementById("btnCancelSettings");
  const inputAvatarWorkerUrl = document.getElementById("inputAvatarWorkerUrl");
  const btnTestColab = document.getElementById("btnTestColab");
  const colabTestResult = document.getElementById("colabTestResult");
  const inputGeminiKey = document.getElementById("inputGeminiKey");
  const inputClaudeKey = document.getElementById("inputClaudeKey");
  const chipGeminiStatus = document.getElementById("chipGeminiStatus");
  const chipClaudeStatus = document.getElementById("chipClaudeStatus");
  const selectGeminiVoice = document.getElementById("selectGeminiVoice");
  const selectClaudeVoice = document.getElementById("selectClaudeVoice");
  const inputSpeechRate = document.getElementById("inputSpeechRate");
  const speechRateValue = document.getElementById("speechRateValue");

  const toastContainer = document.getElementById("toastContainer");

  // =========================================================================
  // Theme (Light / Dark mode met localStorage)
  // =========================================================================
  function applyTheme(theme) {
    const resolved = theme === "light" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", resolved);
    themeLabel.textContent = resolved === "light" ? "Licht" : "Donker";
    try {
      localStorage.setItem(THEME_KEY, resolved);
    } catch {
      // Negeer storage fouten in privacy-modus
    }
  }

  function initTheme() {
    const saved = localStorage.getItem(THEME_KEY);
    applyTheme(saved === "light" ? "light" : "dark");
  }

  themeToggleBtn.addEventListener("click", () => {
    const current = document.documentElement.getAttribute("data-theme");
    applyTheme(current === "light" ? "dark" : "light");
  });

  // =========================================================================
  // Timer & Toasts
  // =========================================================================
  function startTimer() {
    setInterval(() => {
      const elapsedSec = Math.floor((Date.now() - state.sessionStart) / 1000);
      const mins = String(Math.floor(elapsedSec / 60)).padStart(2, "0");
      const secs = String(elapsedSec % 60).padStart(2, "0");
      meetingTimer.textContent = `${mins}:${secs}`;
    }, 1000);
  }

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

  // =========================================================================
  // Web Speech API — Text-to-Speech (TTS) + Audio-Lock (`speech_done`)
  // =========================================================================
  function populateVoices() {
    if (!("speechSynthesis" in window)) return;
    const allVoices = window.speechSynthesis.getVoices() || [];
    if (allVoices.length === 0) return;

    state.voices = allVoices;
    const nlVoices = allVoices.filter((v) => v.lang.toLowerCase().startsWith("nl"));
    const preferred = nlVoices.length >= 2 ? nlVoices : nlVoices.concat(allVoices.filter((v) => !v.lang.toLowerCase().startsWith("nl")));

    if (!state.selectedVoices.gemini && preferred[0]) {
      state.selectedVoices.gemini = preferred[0].voiceURI;
    }
    if (!state.selectedVoices.claude) {
      const second = preferred.find((v) => v.voiceURI !== state.selectedVoices.gemini) || preferred[0];
      if (second) state.selectedVoices.claude = second.voiceURI;
    }

    renderVoiceSelect(selectGeminiVoice, state.selectedVoices.gemini);
    renderVoiceSelect(selectClaudeVoice, state.selectedVoices.claude);
  }

  function renderVoiceSelect(selectEl, currentUri) {
    if (!selectEl) return;
    selectEl.innerHTML = "";
    const sorted = [...state.voices].sort((a, b) => {
      const aNl = a.lang.toLowerCase().startsWith("nl") ? 0 : 1;
      const bNl = b.lang.toLowerCase().startsWith("nl") ? 0 : 1;
      return aNl - bNl || a.name.localeCompare(b.name);
    });

    sorted.forEach((voice) => {
      const option = document.createElement("option");
      option.value = voice.voiceURI;
      option.textContent = `${voice.name} (${voice.lang})`;
      if (voice.voiceURI === currentUri) option.selected = true;
      selectEl.appendChild(option);
    });
  }

  function findVoice(agentId) {
    const uri = state.selectedVoices[agentId];
    return state.voices.find((v) => v.voiceURI === uri) || null;
  }

  function confirmSpeechDone(turnId, reason = "ended") {
    if (state.speechWatchdog) {
      clearTimeout(state.speechWatchdog);
      state.speechWatchdog = null;
    }
    if (!turnId || state.currentSpeechTurnId !== turnId) {
      return;
    }
    state.currentSpeechTurnId = null;
    avatarStage.stopAllColabMedia();
    sendPayload({ action: "speech_done", turn_id: turnId, reason });
  }

  function stopAllSpeech() {
    if (state.speechWatchdog) {
      clearTimeout(state.speechWatchdog);
      state.speechWatchdog = null;
    }
    state.currentSpeechTurnId = null;
    if ("speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }
    avatarStage.stopAllColabMedia();
  }

  function speakAgentTurn(entry, turnId, awaitSpeech, avatarMedia) {
    const speakerId = entry.speaker;

    // Toon live ondertiteling op de tegel van de sprekende agent
    updateTileCaption(speakerId, entry.text);

    // Start Colab GPU video/frames indien aangeleverd
    if (avatarMedia) {
      avatarStage.playColabMedia(speakerId, avatarMedia);
    }

    if (!awaitSpeech) return;

    state.currentSpeechTurnId = turnId;

    // Als geluid op mute staat of browser geen TTS ondersteunt: bevestig snel met korte lees-pauze
    if (state.ttsMuted || !("speechSynthesis" in window)) {
      const silentMs = Math.min(2400, Math.max(900, entry.text.length * 10));
      state.speechWatchdog = setTimeout(() => {
        confirmSpeechDone(turnId, state.ttsMuted ? "muted" : "unsupported");
      }, silentMs);
      return;
    }

    window.speechSynthesis.cancel();

    const utterance = new SpeechSynthesisUtterance(entry.text);
    utterance.lang = "nl-NL";

    const voice = findVoice(speakerId);
    if (voice) {
      utterance.voice = voice;
      utterance.lang = voice.lang || "nl-NL";
    }

    // Geef Gemini en Claude twee duidelijk herkenbare stemprofielen
    if (speakerId === "gemini") {
      utterance.pitch = 1.06;
      utterance.rate = Math.min(1.4, state.speechRate * 1.02);
    } else {
      utterance.pitch = 0.86;
      utterance.rate = Math.max(0.78, state.speechRate * 0.96);
    }

    utterance.onstart = () => {
      setActiveSpeaker(speakerId, entry.speaker_name, "speaking");
    };

    utterance.onend = () => {
      confirmSpeechDone(turnId, "ended");
    };

    utterance.onerror = () => {
      confirmSpeechDone(turnId, "error");
    };

    // Watchdog-fallback als een browser onend mist (bijv. achtergrondtab of geblokkeerde audio)
    const fallbackMs = Math.max(5500, Math.min(25000, entry.text.length * 80 + 4000));
    state.speechWatchdog = setTimeout(() => {
      confirmSpeechDone(turnId, "client_timeout");
    }, fallbackMs);

    try {
      window.speechSynthesis.speak(utterance);
    } catch {
      confirmSpeechDone(turnId, "exception");
    }
  }

  if ("speechSynthesis" in window) {
    populateVoices();
    window.speechSynthesis.addEventListener("voiceschanged", populateVoices);
  }

  // =========================================================================
  // Web Speech API — Speech-to-Text (Microfoon dicteren)
  // =========================================================================
  function toggleMicrophone() {
    const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SpeechRecognition) {
      showToast("Spraak-naar-tekst wordt niet ondersteund door deze browser (gebruik Chrome/Edge/Safari).", "warning");
      return;
    }

    if (state.isListening && state.recognition) {
      state.recognition.stop();
      return;
    }

    const recognition = new SpeechRecognition();
    recognition.lang = "nl-NL";
    recognition.interimResults = true;
    recognition.continuous = false;
    state.recognition = recognition;

    let finalTranscript = "";

    recognition.onstart = () => {
      state.isListening = true;
      btnMic.classList.add("is-recording");
      sttBannerText.textContent = "Luisteren via microfoon (spreek je stelling in)...";
      sttBanner.classList.remove("hidden");
      setActiveSpeaker("user", "Jij", "speaking");
    };

    recognition.onresult = (event) => {
      let interim = "";
      for (let i = event.resultIndex; i < event.results.length; i++) {
        const chunk = event.results[i][0].transcript;
        if (event.results[i].isFinal) {
          finalTranscript += chunk;
        } else {
          interim += chunk;
        }
      }
      const preview = (finalTranscript + interim).trim();
      if (preview) {
        sttBannerText.textContent = `"${preview}"`;
        messageInput.value = preview;
        autoResizeInput();
      }
    };

    recognition.onerror = (event) => {
      if (event.error !== "no-speech" && event.error !== "aborted") {
        showToast(`Microfoonfout: ${event.error}`, "error");
      }
    };

    recognition.onend = () => {
      state.isListening = false;
      btnMic.classList.remove("is-recording");
      sttBanner.classList.add("hidden");

      if (!state.isBusy) {
        setActiveSpeaker(null);
      }

      const spoken = finalTranscript.trim();
      if (spoken) {
        submitUserMessage(spoken);
      }
    };

    try {
      recognition.start();
    } catch {
      showToast("Kon de microfoon niet starten.", "error");
    }
  }

  // =========================================================================
  // UI Status & Tegels
  // =========================================================================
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
    resetBtn.disabled = !state.connected;
  }

  function updateTileCaption(speakerId, text) {
    Object.entries(tileCaptions).forEach(([id, el]) => {
      if (!el) return;
      if (id === speakerId && text) {
        el.textContent = text;
        el.classList.remove("hidden");
      } else if (id !== speakerId) {
        el.classList.add("hidden");
      }
    });
  }

  function setActiveSpeaker(speakerId, speakerName = null, phase = "speaking") {
    state.activeSpeaker = speakerId;
    state.activePhase = speakerId ? phase : null;

    avatarStage.setSpeakerActivity(speakerId, phase);

    Object.entries(participantCards).forEach(([id, card]) => {
      if (!card) return;
      const isActive = id === speakerId;
      card.classList.toggle("is-speaking", isActive);
      const statusText = card.querySelector(".status-text");
      if (statusText) {
        if (isActive) {
          statusText.textContent = phase === "thinking" ? "Formuleert..." : "Aan het woord";
        } else {
          statusText.textContent = id === "user" ? "Gereed" : "Luistert";
        }
      }
    });

    if (!speakerId) {
      Object.values(tileCaptions).forEach((el) => el && el.classList.add("hidden"));
    }

    activeBanner.classList.remove("gemini", "claude");
    if (speakerId === "gemini" || speakerId === "claude") {
      const label = speakerName || (speakerId === "gemini" ? "Gemini" : "Claude");
      activeBanner.classList.add(speakerId);
      activeBannerText.textContent =
        phase === "thinking"
          ? `${label} denkt na (Caveman-modus)...`
          : `${label} spreekt (audio-lock actief)...`;
      activeBanner.classList.remove("hidden");
    } else {
      activeBanner.classList.add("hidden");
    }
  }

  function pulseUserSpeaking(durationMs = 1000) {
    if (state.activeSpeaker && state.activeSpeaker !== "user") return;
    if (state.userPulseTimer) clearTimeout(state.userPulseTimer);

    const userCard = participantCards.user;
    if (!userCard) return;

    userCard.classList.add("is-speaking");
    avatarStage.pulseUser(durationMs);
    const statusText = userCard.querySelector(".status-text");
    if (statusText) statusText.textContent = "Aan het woord";

    state.userPulseTimer = setTimeout(() => {
      if (state.activeSpeaker !== "user" && !state.isListening) {
        userCard.classList.remove("is-speaking");
        if (statusText) statusText.textContent = "Gereed";
      }
    }, durationMs);
  }

  function updatePanelAndAvatarBadges(data) {
    panelModeBadge.classList.remove("live");
    if (data.panel_mode === "live") {
      panelModeBadge.textContent = "Live API-modus";
      panelModeBadge.classList.add("live");
    } else if (data.panel_mode === "hybrid") {
      panelModeBadge.textContent = "Hybride modus";
      panelModeBadge.classList.add("live");
    } else {
      panelModeBadge.textContent = "Simulatiemodus";
    }

    const isColab = data.avatar_mode === "colab";
    avatarModeBadge.textContent = isColab ? "Colab GPU Avatar" : "Lokale Avatar";
    avatarModeBadge.classList.toggle("colab", isColab);

    if (Array.isArray(data.participants)) {
      data.participants.forEach((p) => {
        const badge = document.getElementById(`mode-${p.id}`);
        if (!badge) return;
        const isLive = p.mode === "live";
        badge.textContent = isLive ? "Live" : "Simulatie";
        badge.classList.toggle("tag-live", isLive);
        badge.classList.toggle("tag-mock", !isLive);
      });
    }

    if (data.settings) {
      state.settings = data.settings;
      syncSettingsModalFields();
    }
  }

  // =========================================================================
  // Transcript / Chat Zijbalk
  // =========================================================================
  function setChatSidebarOpen(open) {
    state.chatOpen = Boolean(open);
    chatSidebar.classList.toggle("collapsed", !state.chatOpen);
    btnToggleChat.classList.toggle("is-on", state.chatOpen);
    if (state.chatOpen) {
      state.unreadCount = 0;
      chatUnreadBadge.classList.add("hidden");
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
    meta.appendChild(speaker);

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
    transcriptFeed.appendChild(createMessageElement(entry));
    state.messageCount += 1;
    updateMessageCount();
    transcriptFeed.scrollTop = transcriptFeed.scrollHeight;

    if (!state.chatOpen) {
      state.unreadCount += 1;
      chatUnreadBadge.textContent = String(state.unreadCount);
      chatUnreadBadge.classList.remove("hidden");
    }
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

  // =========================================================================
  // Instellingen Modal (OAuth / API / Colab GPU / TTS)
  // =========================================================================
  function syncSettingsModalFields() {
    const s = state.settings || {};
    inputAvatarWorkerUrl.value = s.avatar_worker_url || "";

    chipGeminiStatus.textContent = s.gemini_configured ? "Live actief" : "Simulatie";
    chipGeminiStatus.classList.toggle("live", Boolean(s.gemini_configured));

    chipClaudeStatus.textContent = s.claude_configured ? "Live actief" : "Simulatie";
    chipClaudeStatus.classList.toggle("live", Boolean(s.claude_configured));

    inputSpeechRate.value = String(state.speechRate);
    speechRateValue.textContent = `${state.speechRate.toFixed(2)}x`;
  }

  function openSettingsModal() {
    syncSettingsModalFields();
    inputGeminiKey.value = "";
    inputClaudeKey.value = "";
    settingsModal.classList.remove("hidden");
  }

  function closeSettingsModal() {
    settingsModal.classList.add("hidden");
  }

  btnTestColab.addEventListener("click", async () => {
    const url = inputAvatarWorkerUrl.value.trim();
    colabTestResult.textContent = "Verbinding met Colab GPU worker testen...";
    try {
      const resp = await fetch("/api/avatar-worker/test", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url }),
      });
      const data = await resp.json();
      colabTestResult.textContent = data.message || (data.ok ? "Verbonden!" : "Niet bereikbaar.");
      showToast(data.message || "Test voltooid.", data.ok ? "info" : "warning");
    } catch {
      colabTestResult.textContent = "Kon de lokale backend niet bereiken voor de test.";
    }
  });

  inputSpeechRate.addEventListener("input", () => {
    state.speechRate = Number(inputSpeechRate.value) || 1.05;
    speechRateValue.textContent = `${state.speechRate.toFixed(2)}x`;
    try {
      localStorage.setItem(TTS_RATE_KEY, String(state.speechRate));
    } catch {}
  });

  selectGeminiVoice.addEventListener("change", () => {
    state.selectedVoices.gemini = selectGeminiVoice.value;
  });

  selectClaudeVoice.addEventListener("change", () => {
    state.selectedVoices.claude = selectClaudeVoice.value;
  });

  settingsForm.addEventListener("submit", async (event) => {
    event.preventDefault();

    const payload = {
      avatar_worker_url: inputAvatarWorkerUrl.value.trim(),
    };

    const gKey = inputGeminiKey.value.trim();
    if (gKey) {
      if (gKey.startsWith("ya29.")) {
        payload.gemini_oauth_token = gKey;
      } else {
        payload.gemini_api_key = gKey;
      }
    }

    const cKey = inputClaudeKey.value.trim();
    if (cKey) {
      if (cKey.startsWith("sk-ant-")) {
        payload.anthropic_api_key = cKey;
      } else {
        payload.claude_oauth_token = cKey;
      }
    }

    try {
      const resp = await fetch("/api/settings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (!resp.ok) throw new Error("Kon instellingen niet opslaan");
      showToast("Instellingen opgeslagen.", "info");
      closeSettingsModal();
    } catch (err) {
      showToast(`Opslaan mislukt: ${err.message}`, "error");
    }
  });

  // =========================================================================
  // WebSocket communicatie
  // =========================================================================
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
      stopAllSpeech();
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
        updatePanelAndAvatarBadges(data);
        if (Array.isArray(data.caveman_rules) && data.caveman_rules.length > 0) {
          cavemanRulesList.innerHTML = "";
          data.caveman_rules.forEach((rule) => {
            const li = document.createElement("li");
            li.textContent = rule;
            cavemanRulesList.appendChild(li);
          });
        }
        renderFullTimeline(data.timeline);
        setActiveSpeaker(data.active_speaker, null, data.active_phase || "speaking");
        syncControls();
        break;

      case "message":
        if (data.entry) {
          appendMessage(data.entry);
          if (data.entry.speaker === "gemini" || data.entry.speaker === "claude") {
            speakAgentTurn(
              data.entry,
              data.turn_id,
              Boolean(data.await_speech),
              data.avatar_media || null
            );
          } else if (data.entry.speaker === "user") {
            updateTileCaption("user", data.entry.text);
          }
        }
        break;

      case "speaker_state":
        state.isBusy = Boolean(data.is_busy);
        setActiveSpeaker(data.speaker || null, data.speaker_name || null, data.phase || "speaking");
        syncControls();
        break;

      case "speaker_pulse":
        if (data.speaker === "user") {
          pulseUserSpeaking(data.duration_ms || 1000);
        }
        break;

      case "stop_speech":
        stopAllSpeech();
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

  // =========================================================================
  // Event Listeners & Toolbar Interacties
  // =========================================================================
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

      const pendingText = messageInput.value.trim();
      if (pendingText) {
        submitUserMessage(pendingText);
      }

      sendPayload({ action: "request_turn", target, wait_for_speech: true });
    });
  });

  document.querySelectorAll(".starter-chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      const prompt = chip.dataset.prompt;
      if (prompt) submitUserMessage(prompt);
    });
  });

  btnMic.addEventListener("click", toggleMicrophone);

  btnCamera.addEventListener("click", () => {
    state.cameraOn = !state.cameraOn;
    btnCamera.classList.toggle("is-on", state.cameraOn);
    btnCamera.classList.toggle("is-muted", !state.cameraOn);
    btnCamera.querySelector(".cam-on-icon").classList.toggle("hidden", !state.cameraOn);
    btnCamera.querySelector(".cam-off-icon").classList.toggle("hidden", state.cameraOn);
    cameraOffOverlay.classList.toggle("hidden", state.cameraOn);
  });

  btnTtsMute.addEventListener("click", () => {
    state.ttsMuted = !state.ttsMuted;
    btnTtsMute.classList.toggle("is-on", !state.ttsMuted);
    btnTtsMute.classList.toggle("is-muted", state.ttsMuted);
    btnTtsMute.querySelector(".tts-on-icon").classList.toggle("hidden", state.ttsMuted);
    btnTtsMute.querySelector(".tts-off-icon").classList.toggle("hidden", !state.ttsMuted);

    if (state.ttsMuted && state.currentSpeechTurnId) {
      const activeTurn = state.currentSpeechTurnId;
      if ("speechSynthesis" in window) window.speechSynthesis.cancel();
      confirmSpeechDone(activeTurn, "user_muted");
    }
    showToast(state.ttsMuted ? "Spraakuitvoer (TTS) gedempt." : "Spraakuitvoer (TTS) ingeschakeld.");
  });

  btnToggleChat.addEventListener("click", () => setChatSidebarOpen(!state.chatOpen));
  btnCloseChat.addEventListener("click", () => setChatSidebarOpen(false));

  btnSettings.addEventListener("click", openSettingsModal);
  btnCloseSettings.addEventListener("click", closeSettingsModal);
  btnCancelSettings.addEventListener("click", closeSettingsModal);
  settingsModal.addEventListener("click", (event) => {
    if (event.target === settingsModal) closeSettingsModal();
  });

  resetBtn.addEventListener("click", () => {
    stopAllSpeech();
    sendPayload({ action: "hangup" });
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
  initTheme();
  startTimer();
  connectWebSocket();
})();
