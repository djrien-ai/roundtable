(() => {
  "use strict";

  const THEME_KEY = "roundtable_theme";

  const MODE_LABELS = {
    mock: "Simulatie",
    cli: "CLI",
    api: "API",
    openai_compatible: "Custom / Ollama",
  };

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

    // Neurale TTS (edge-tts) + Web Audio API lip-sync state
    ttsLanguage: "nl",
    ttsRateFactor: 1.05,
    ttsVoices: {
      gemini: "nl-BE-ArnaudNeural",
      claude: "nl-NL-FennaNeural",
      custom: "nl-BE-DenaNeural",
    },
    voiceCatalog: null,
    audioCtx: null,
    activeAudioSource: null,
    activeAudioAbort: null,
    lipSyncRaf: null,

    // Browser Web Speech API fallback voices
    browserVoices: [],

    currentSpeechTurnId: null,
    speechWatchdog: null,
    recognition: null,
    isListening: false,
    reconnectTimer: null,
    userPulseTimer: null,
    sessionStart: Date.now(),
    settings: {},
    providerDetection: null,
    participantsById: {},
  };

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

  const videoGrid = document.getElementById("videoGrid");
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

  const btnTurnCustom = document.getElementById("btnTurnCustom");
  const btnTurnCustomLabel = document.getElementById("btnTurnCustomLabel");

  const turnButtons = [
    document.getElementById("btnTurnGemini"),
    document.getElementById("btnTurnClaude"),
    btnTurnCustom,
    document.getElementById("btnTurnRound"),
  ];

  const participantCards = {
    user: document.getElementById("card-user"),
    gemini: document.getElementById("card-gemini"),
    claude: document.getElementById("card-claude"),
    custom: document.getElementById("card-custom"),
  };

  const tileCaptions = {
    user: document.getElementById("caption-user"),
    gemini: document.getElementById("caption-gemini"),
    claude: document.getElementById("caption-claude"),
    custom: document.getElementById("caption-custom"),
  };

  // Instellingen modal DOM
  const settingsModal = document.getElementById("settingsModal");
  const settingsForm = document.getElementById("settingsForm");
  const btnCloseSettings = document.getElementById("btnCloseSettings");
  const btnCancelSettings = document.getElementById("btnCancelSettings");

  const detectGeminiCli = document.getElementById("detectGeminiCli");
  const detectClaudeCli = document.getElementById("detectClaudeCli");
  const detectOllama = document.getElementById("detectOllama");
  const detectEnvKeys = document.getElementById("detectEnvKeys");

  const geminiMode = document.getElementById("geminiMode");
  const geminiModel = document.getElementById("geminiModel");
  const geminiApiKey = document.getElementById("geminiApiKey");
  const geminiBaseUrl = document.getElementById("geminiBaseUrl");
  const chipGeminiStatus = document.getElementById("chipGeminiStatus");

  const claudeMode = document.getElementById("claudeMode");
  const claudeModel = document.getElementById("claudeModel");
  const claudeApiKey = document.getElementById("claudeApiKey");
  const claudeBaseUrl = document.getElementById("claudeBaseUrl");
  const chipClaudeStatus = document.getElementById("chipClaudeStatus");

  const customEnabled = document.getElementById("customEnabled");
  const customName = document.getElementById("customName");
  const customMode = document.getElementById("customMode");
  const customModel = document.getElementById("customModel");
  const customBaseUrl = document.getElementById("customBaseUrl");
  const customApiKey = document.getElementById("customApiKey");
  const chipCustomStatus = document.getElementById("chipCustomStatus");

  const selectTtsLanguage = document.getElementById("selectTtsLanguage");
  const selectGeminiVoice = document.getElementById("selectGeminiVoice");
  const selectClaudeVoice = document.getElementById("selectClaudeVoice");
  const selectCustomVoice = document.getElementById("selectCustomVoice");
  const inputSpeechRate = document.getElementById("inputSpeechRate");
  const speechRateValue = document.getElementById("speechRateValue");

  const inputAvatarWorkerUrl = document.getElementById("inputAvatarWorkerUrl");
  const btnTestColab = document.getElementById("btnTestColab");
  const colabTestResult = document.getElementById("colabTestResult");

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
    } catch {}
  }

  function initTheme() {
    let saved = "dark";
    try {
      saved = localStorage.getItem(THEME_KEY) || "dark";
    } catch {}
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
    }, 4000);
  }

  // =========================================================================
  // Web Audio API Context + Neurale edge-tts + Browser Fallback + Audio-Lock
  // =========================================================================
  function ensureAudioContext() {
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) return null;
    if (!state.audioCtx) {
      state.audioCtx = new AudioCtx();
    }
    if (state.audioCtx.state === "suspended") {
      state.audioCtx.resume().catch(() => {});
    }
    return state.audioCtx;
  }

  function formatRateToEdgePercent(factor) {
    const pct = Math.round((Number(factor || 1.05) - 1.0) * 100);
    const clamped = Math.max(-35, Math.min(50, pct));
    return `${clamped >= 0 ? "+" : ""}${clamped}%`;
  }

  function parseEdgePercentToFactor(rateStr) {
    if (typeof rateStr === "number") return rateStr;
    const match = String(rateStr || "+5%").match(/^([+-]?\d+)%$/);
    if (!match) return 1.05;
    return Math.max(0.8, Math.min(1.35, 1 + Number(match[1]) / 100));
  }

  function populateBrowserFallbackVoices() {
    if (!("speechSynthesis" in window)) return;
    state.browserVoices = window.speechSynthesis.getVoices() || [];
  }

  if ("speechSynthesis" in window) {
    populateBrowserFallbackVoices();
    window.speechSynthesis.addEventListener("voiceschanged", populateBrowserFallbackVoices);
  }

  function stopLipSyncLoop() {
    if (state.lipSyncRaf) {
      cancelAnimationFrame(state.lipSyncRaf);
      state.lipSyncRaf = null;
    }
    avatarStage.clearAllAudioLevels();
  }

  function stopAllSpeech() {
    if (state.speechWatchdog) {
      clearTimeout(state.speechWatchdog);
      state.speechWatchdog = null;
    }
    if (state.activeAudioAbort) {
      state.activeAudioAbort.abort();
      state.activeAudioAbort = null;
    }
    if (state.activeAudioSource) {
      try {
        state.activeAudioSource.onended = null;
        state.activeAudioSource.stop();
        state.activeAudioSource.disconnect();
      } catch {}
      state.activeAudioSource = null;
    }
    stopLipSyncLoop();
    state.currentSpeechTurnId = null;
    if ("speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }
    avatarStage.stopAllColabMedia();
  }

  function confirmSpeechDone(turnId, reason = "ended") {
    if (state.speechWatchdog) {
      clearTimeout(state.speechWatchdog);
      state.speechWatchdog = null;
    }
    stopLipSyncLoop();
    if (!turnId || state.currentSpeechTurnId !== turnId) {
      return;
    }
    state.currentSpeechTurnId = null;
    avatarStage.stopAllColabMedia();
    sendPayload({ action: "speech_done", turn_id: turnId, reason });
  }

  function speakWithBrowserFallback(entry, turnId) {
    const speakerId = entry.speaker;
    if (!("speechSynthesis" in window)) {
      const silentMs = Math.min(2200, Math.max(900, entry.text.length * 10));
      state.speechWatchdog = setTimeout(() => confirmSpeechDone(turnId, "unsupported"), silentMs);
      return;
    }

    window.speechSynthesis.cancel();
    const utterance = new SpeechSynthesisUtterance(entry.text);
    const langPrefix = state.ttsLanguage === "en" ? "en" : "nl";
    utterance.lang = state.ttsLanguage === "en" ? "en-US" : "nl-NL";

    const matching = state.browserVoices.filter((v) => v.lang.toLowerCase().startsWith(langPrefix));
    if (matching.length > 0) {
      const idx = speakerId === "gemini" ? 0 : speakerId === "claude" ? 1 : 2;
      utterance.voice = matching[idx % matching.length];
    }

    utterance.pitch = speakerId === "gemini" ? 1.05 : speakerId === "claude" ? 0.88 : 0.98;
    utterance.rate = state.ttsRateFactor;

    utterance.onstart = () => setActiveSpeaker(speakerId, entry.speaker_name, "speaking");
    utterance.onend = () => confirmSpeechDone(turnId, "browser_ended");
    utterance.onerror = () => confirmSpeechDone(turnId, "browser_error");

    const fallbackMs = Math.max(5500, Math.min(26000, entry.text.length * 80 + 4000));
    state.speechWatchdog = setTimeout(() => confirmSpeechDone(turnId, "fallback_timeout"), fallbackMs);

    try {
      window.speechSynthesis.speak(utterance);
    } catch {
      confirmSpeechDone(turnId, "browser_exception");
    }
  }

  async function speakAgentTurn(entry, turnId, awaitSpeech, avatarMedia) {
    const speakerId = entry.speaker;
    updateTileCaption(speakerId, entry.text);

    if (avatarMedia) {
      avatarStage.playColabMedia(speakerId, avatarMedia);
    }

    if (!awaitSpeech) return;

    state.currentSpeechTurnId = turnId;

    if (state.ttsMuted) {
      const silentMs = Math.min(2200, Math.max(850, entry.text.length * 10));
      state.speechWatchdog = setTimeout(() => confirmSpeechDone(turnId, "muted"), silentMs);
      return;
    }

    // Probeer eerst neurale Microsoft edge-tts via POST /api/tts + Web Audio API AnalyserNode lip-sync
    const controller = new AbortController();
    state.activeAudioAbort = controller;

    try {
      const resp = await fetch("/api/tts", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal: controller.signal,
        body: JSON.stringify({
          text: entry.text,
          speaker: speakerId,
          voice: state.ttsVoices[speakerId] || null,
          language: state.ttsLanguage,
          rate: formatRateToEdgePercent(state.ttsRateFactor),
        }),
      });

      if (!resp.ok) {
        throw new Error(`HTTP ${resp.status}`);
      }

      const arrayBuffer = await resp.arrayBuffer();
      if (state.currentSpeechTurnId !== turnId) return;

      const audioCtx = ensureAudioContext();
      if (!audioCtx) throw new Error("Geen Web Audio API beschikbaar");
      if (audioCtx.state === "suspended") {
        await audioCtx.resume();
      }

      const audioBuffer = await audioCtx.decodeAudioData(arrayBuffer.slice(0));
      if (state.currentSpeechTurnId !== turnId) return;

      const source = audioCtx.createBufferSource();
      source.buffer = audioBuffer;

      const analyser = audioCtx.createAnalyser();
      analyser.fftSize = 256;
      analyser.smoothingTimeConstant = 0.65;

      source.connect(analyser);
      analyser.connect(audioCtx.destination);
      state.activeAudioSource = source;

      const timeDomain = new Uint8Array(analyser.fftSize);
      const meterTick = () => {
        if (state.currentSpeechTurnId !== turnId) {
          stopLipSyncLoop();
          return;
        }
        analyser.getByteTimeDomainData(timeDomain);
        let sumSq = 0;
        for (let i = 0; i < timeDomain.length; i++) {
          const norm = (timeDomain[i] - 128) / 128;
          sumSq += norm * norm;
        }
        const rms = Math.sqrt(sumSq / timeDomain.length);
        const scaled = Math.min(1, rms * 4.2);
        avatarStage.setAudioLevel(speakerId, scaled);
        state.lipSyncRaf = requestAnimationFrame(meterTick);
      };

      const maxWaitMs = Math.max(4000, Math.round(audioBuffer.duration * 1000) + 2500);
      state.speechWatchdog = setTimeout(() => {
        confirmSpeechDone(turnId, "audio_timeout");
      }, maxWaitMs);

      source.onended = () => {
        if (state.activeAudioSource === source) {
          state.activeAudioSource = null;
        }
        confirmSpeechDone(turnId, "neural_ended");
      };

      setActiveSpeaker(speakerId, entry.speaker_name, "speaking");
      source.start(0);
      state.lipSyncRaf = requestAnimationFrame(meterTick);
    } catch (err) {
      if (err && err.name === "AbortError") return;
      if (state.currentSpeechTurnId !== turnId) return;
      // Automatische offline/fout fallback naar browser Web Speech API
      speakWithBrowserFallback(entry, turnId);
    } finally {
      if (state.activeAudioAbort === controller) {
        state.activeAudioAbort = null;
      }
    }
  }

  // =========================================================================
  // Web Speech API — Speech-to-Text (Microfoon)
  // =========================================================================
  function toggleMicrophone() {
    const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SpeechRecognition) {
      showToast("Spraak-naar-tekst wordt niet ondersteund door deze browser.", "warning");
      return;
    }

    if (state.isListening && state.recognition) {
      state.recognition.stop();
      return;
    }

    const recognition = new SpeechRecognition();
    recognition.lang = state.ttsLanguage === "en" ? "en-US" : "nl-NL";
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
      if (!state.isBusy) setActiveSpeaker(null);

      const spoken = finalTranscript.trim();
      if (spoken) submitUserMessage(spoken);
    };

    try {
      recognition.start();
    } catch {
      showToast("Kon de microfoon niet starten.", "error");
    }
  }

  // =========================================================================
  // UI Status, Deelnemertegels & Badges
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
      if (btn) btn.disabled = disableTurns;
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

    activeBanner.classList.remove("gemini", "claude", "custom");
    if (speakerId && speakerId !== "user") {
      const pInfo = state.participantsById[speakerId];
      const label = speakerName || (pInfo ? pInfo.name : speakerId);
      activeBanner.classList.add(speakerId);
      activeBannerText.textContent =
        phase === "thinking"
          ? `${label} denkt na (Caveman-modus)...`
          : `${label} spreekt (neurale audio-lock)...`;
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
    const pm = data.panel_mode || "mock";
    if (pm === "mock") {
      panelModeBadge.textContent = "Simulatiemodus";
    } else if (pm === "cli") {
      panelModeBadge.textContent = "Lokale CLI-modus";
      panelModeBadge.classList.add("live");
    } else if (pm === "api") {
      panelModeBadge.textContent = "Directe API-modus";
      panelModeBadge.classList.add("live");
    } else if (pm === "openai_compatible") {
      panelModeBadge.textContent = "Ollama / Custom";
      panelModeBadge.classList.add("live");
    } else if (pm === "hybrid") {
      panelModeBadge.textContent = "Hybride modus";
      panelModeBadge.classList.add("live");
    } else {
      panelModeBadge.textContent = "Live modus";
      panelModeBadge.classList.add("live");
    }

    const isColab = data.avatar_mode === "colab";
    avatarModeBadge.textContent = isColab ? "Colab GPU Avatar" : "Lokale Avatar";
    avatarModeBadge.classList.toggle("colab", isColab);

    let customActive = false;
    if (Array.isArray(data.participants)) {
      data.participants.forEach((p) => {
        state.participantsById[p.id] = p;
        const badge = document.getElementById(`mode-${p.id}`);
        if (badge) {
          const isLive = p.mode !== "mock";
          const modeLabel = MODE_LABELS[p.mode] || p.mode;
          badge.textContent = isLive && p.model ? `${modeLabel} · ${p.model}` : modeLabel;
          badge.classList.toggle("tag-live", isLive);
          badge.classList.toggle("tag-mock", !isLive);
        }

        const nameEl = document.getElementById(`name-${p.id}`);
        if (nameEl && p.name) nameEl.textContent = p.name;

        const roleEl = document.getElementById(`role-${p.id}`);
        if (roleEl && p.role) roleEl.textContent = `· ${p.role}`;

        if (p.id === "custom") {
          customActive = Boolean(p.enabled);
          participantCards.custom.classList.toggle("hidden", !customActive);
          btnTurnCustom.classList.toggle("hidden", !customActive);
          btnTurnCustomLabel.textContent = (p.name || "Custom").split("/")[0].trim();
        }
      });
    }

    videoGrid.classList.toggle("has-four", customActive);

    if (data.settings) {
      state.settings = data.settings;
      if (data.settings.tts) {
        state.ttsLanguage = data.settings.tts.language || "nl";
        state.ttsRateFactor = parseEdgePercentToFactor(data.settings.tts.rate);
        state.ttsVoices = { ...state.ttsVoices, ...(data.settings.tts.voices || {}) };
        if (data.settings.tts.catalog) {
          state.voiceCatalog = data.settings.tts.catalog;
        }
      }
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
      entry.speaker === "user"
        ? "JIJ"
        : entry.speaker === "gemini"
        ? "G"
        : entry.speaker === "claude"
        ? "C"
        : (entry.speaker_name || "3").slice(0, 2).toUpperCase();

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
      modeTag.textContent = MODE_LABELS[entry.mode] || entry.mode || "Simulatie";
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
  // Instellingen Modal v3 + Auto-Detectie (/api/providers/status)
  // =========================================================================
  async function fetchProviderDetection() {
    try {
      const resp = await fetch("/api/providers/status");
      if (!resp.ok) return;
      const data = await resp.json();
      state.providerDetection = data;
      renderDetectionBar(data);
    } catch {}
  }

  function renderDetectionBar(data) {
    if (!data) return;
    const gCli = Boolean(data.cli && data.cli.gemini && data.cli.gemini.available);
    const cCli = Boolean(data.cli && data.cli.claude && data.cli.claude.available);
    const ollamaUp = Boolean(data.ollama && data.ollama.running);
    const keys = data.env_keys || {};
    const foundKeys = Object.entries(keys)
      .filter(([, present]) => present)
      .map(([k]) => k.replace("_API_KEY", "").replace("_OAUTH_TOKEN", ""));

    detectGeminiCli.textContent = gCli ? "gemini CLI: gevonden" : "gemini CLI: niet gevonden";
    detectGeminiCli.classList.toggle("ok", gCli);

    detectClaudeCli.textContent = cCli ? "claude CLI: gevonden" : "claude CLI: niet gevonden";
    detectClaudeCli.classList.toggle("ok", cCli);

    detectOllama.textContent = ollamaUp
      ? `Ollama: actief (${(data.ollama.models || []).length} modellen)`
      : "Ollama: offline";
    detectOllama.classList.toggle("ok", ollamaUp);

    detectEnvKeys.textContent =
      foundKeys.length > 0 ? `.env keys: ${[...new Set(foundKeys)].join(", ")}` : ".env keys: geen";
    detectEnvKeys.classList.toggle("ok", foundKeys.length > 0);
  }

  function updateProviderFieldVisibility(agentId, mode) {
    const baseUrlWrap = document.querySelector(`.field-baseurl-${agentId}`);
    const keyWrap = document.querySelector(`.field-key-${agentId}`);
    if (baseUrlWrap) {
      baseUrlWrap.classList.toggle("hidden", mode !== "openai_compatible");
    }
    if (keyWrap) {
      keyWrap.classList.toggle("hidden", mode === "mock" || mode === "cli");
    }
  }

  function renderNeuralVoiceSelects(lang) {
    const catalog = state.voiceCatalog && state.voiceCatalog.voices ? state.voiceCatalog.voices : null;
    if (!catalog) return;
    const options = catalog[lang] || catalog.nl || [];
    const defaults = (state.voiceCatalog.defaults && state.voiceCatalog.defaults[lang]) || {};

    [
      { el: selectGeminiVoice, id: "gemini" },
      { el: selectClaudeVoice, id: "claude" },
      { el: selectCustomVoice, id: "custom" },
    ].forEach(({ el, id }) => {
      if (!el) return;
      const current = state.ttsVoices[id];
      const matchesLang = options.some((o) => o.id === current);
      const selectedId = matchesLang ? current : defaults[id] || (options[0] && options[0].id) || "";
      el.innerHTML = "";
      options.forEach((v) => {
        const opt = document.createElement("option");
        opt.value = v.id;
        opt.textContent = v.label;
        if (v.id === selectedId) opt.selected = true;
        el.appendChild(opt);
      });
    });
  }

  function syncSettingsModalFields() {
    const s = state.settings || {};
    const providers = s.providers || {};

    inputAvatarWorkerUrl.value = s.avatar_worker_url || "";

    const g = providers.gemini || {};
    geminiMode.value = g.mode || "mock";
    geminiModel.value = g.model || "gemini-2.5-flash";
    geminiBaseUrl.value = g.base_url || "http://localhost:11434/v1";
    chipGeminiStatus.textContent =
      (MODE_LABELS[g.mode] || "Simulatie") + (g.has_api_key ? " · key ok" : "");
    chipGeminiStatus.classList.toggle("live", g.mode && g.mode !== "mock");
    updateProviderFieldVisibility("gemini", geminiMode.value);

    const c = providers.claude || {};
    claudeMode.value = c.mode || "mock";
    claudeModel.value = c.model || "claude-sonnet-4-20250514";
    claudeBaseUrl.value = c.base_url || "http://localhost:11434/v1";
    chipClaudeStatus.textContent =
      (MODE_LABELS[c.mode] || "Simulatie") + (c.has_api_key ? " · key ok" : "");
    chipClaudeStatus.classList.toggle("live", c.mode && c.mode !== "mock");
    updateProviderFieldVisibility("claude", claudeMode.value);

    const cu = providers.custom || {};
    customEnabled.checked = Boolean(cu.enabled);
    customName.value = cu.display_name || "ChatGPT / Custom";
    customMode.value = cu.mode || "mock";
    customModel.value = cu.model || "gpt-4o-mini";
    customBaseUrl.value = cu.base_url || "http://localhost:11434/v1";
    chipCustomStatus.textContent = cu.enabled
      ? (MODE_LABELS[cu.mode] || "Simulatie") + (cu.has_api_key ? " · key ok" : "")
      : "Uitgeschakeld";
    chipCustomStatus.classList.toggle("live", Boolean(cu.enabled));
    updateProviderFieldVisibility("custom", customMode.value);

    selectTtsLanguage.value = state.ttsLanguage;
    inputSpeechRate.value = String(state.ttsRateFactor);
    speechRateValue.textContent = `${state.ttsRateFactor.toFixed(2)}x (${formatRateToEdgePercent(state.ttsRateFactor)})`;
    renderNeuralVoiceSelects(state.ttsLanguage);
  }

  function openSettingsModal() {
    syncSettingsModalFields();
    geminiApiKey.value = "";
    claudeApiKey.value = "";
    customApiKey.value = "";
    settingsModal.classList.remove("hidden");
    fetchProviderDetection();
  }

  function closeSettingsModal() {
    settingsModal.classList.add("hidden");
  }

  document.querySelectorAll(".provider-mode-select").forEach((sel) => {
    sel.addEventListener("change", () => {
      updateProviderFieldVisibility(sel.dataset.agent, sel.value);
    });
  });

  selectTtsLanguage.addEventListener("change", () => {
    renderNeuralVoiceSelects(selectTtsLanguage.value);
  });

  inputSpeechRate.addEventListener("input", () => {
    const val = Number(inputSpeechRate.value) || 1.05;
    speechRateValue.textContent = `${val.toFixed(2)}x (${formatRateToEdgePercent(val)})`;
  });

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

  settingsForm.addEventListener("submit", async (event) => {
    event.preventDefault();

    const rateVal = Number(inputSpeechRate.value) || 1.05;
    const payload = {
      avatar_worker_url: inputAvatarWorkerUrl.value.trim(),
      tts: {
        language: selectTtsLanguage.value,
        rate: formatRateToEdgePercent(rateVal),
        voices: {
          gemini: selectGeminiVoice.value,
          claude: selectClaudeVoice.value,
          custom: selectCustomVoice.value,
        },
      },
      providers: {
        gemini: {
          mode: geminiMode.value,
          api_vendor: "gemini",
          model: geminiModel.value.trim(),
          base_url: geminiBaseUrl.value.trim(),
          api_key: geminiApiKey.value.trim() || undefined,
        },
        claude: {
          mode: claudeMode.value,
          api_vendor: "claude",
          model: claudeModel.value.trim(),
          base_url: claudeBaseUrl.value.trim(),
          api_key: claudeApiKey.value.trim() || undefined,
        },
        custom: {
          enabled: customEnabled.checked,
          display_name: customName.value.trim() || "ChatGPT / Custom",
          mode: customMode.value,
          api_vendor: "openai",
          model: customModel.value.trim(),
          base_url: customBaseUrl.value.trim(),
          api_key: customApiKey.value.trim() || undefined,
        },
      },
    };

    try {
      const resp = await fetch("/api/settings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      showToast("Instellingen lokaal opgeslagen (config.local.json / .env).", "info");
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

    ws.addEventListener("open", () => setConnectionStatus("connected"));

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

    ws.addEventListener("error", () => ws.close());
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
          if (data.entry.speaker !== "user") {
            speakAgentTurn(
              data.entry,
              data.turn_id,
              Boolean(data.await_speech),
              data.avatar_media || null
            );
          } else {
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
  // Interacties
  // =========================================================================
  function autoResizeInput() {
    messageInput.style.height = "auto";
    messageInput.style.height = `${Math.min(messageInput.scrollHeight, 120)}px`;
  }

  function submitUserMessage(textOverride = null) {
    ensureAudioContext();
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
    if (!btn) return;
    btn.addEventListener("click", () => {
      ensureAudioContext();
      const target = btn.dataset.target;
      if (!target || state.isBusy) return;

      const pendingText = messageInput.value.trim();
      if (pendingText) submitUserMessage(pendingText);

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
      stopAllSpeech();
      state.currentSpeechTurnId = activeTurn;
      confirmSpeechDone(activeTurn, "user_muted");
    }
    showToast(state.ttsMuted ? "Neurale stemmen (TTS) gedempt." : "Neurale stemmen (TTS) ingeschakeld.");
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
  fetchProviderDetection();
})();
