(() => {
  "use strict";

  const THEME_KEY = "roundtable_theme";
  const AUTOFLOW_KEY = "roundtable_autoflow";
  const STT_SILENCE_MS = 1300;

  // Slim wachten: onafgemaakte zinnen ("I want to ask Lucia...", "so...") krijgen meer tijd,
  // een duidelijke vraag ("...?") wordt sneller verstuurd.
  function silenceDelayFor(text) {
    const t = (text || "").trim().toLowerCase();
    const words = t.split(/\s+/).filter(Boolean);
    if (/\?\s*$/.test(t) && words.length >= 3) return 900;
    if (
      /\b(i want to ask|i wanna ask|i have a question|i've got a question|quick question|let me ask|can i ask|hold on|wait)\b/.test(t) ||
      /\b(and|so|but|or|because|like|um+|uh+|the|a|an|to|about|that|if|with|of|for|you know|i mean)$/.test(t)
    ) {
      return 2600;
    }
    if (words.length < 4) return 2000;
    return STT_SILENCE_MS;
  }

  const MODE_LABELS = {
    mock: "Simulatie",
    cli: "CLI",
    api: "API",
    openai_compatible: "Custom / Ollama",
    live: "Gemini Live",
  };

  const STARTER_PRESETS = {
    standard: {
      badge: "Roundtable v4 · Auto-Flow actief",
      title: "Start een natuurlijk panelgesprek",
      desc: 'Typ en druk op <strong>Enter</strong> (of zet je <strong>Mic</strong> aan) — het panel reageert direct. Noem je <em>"Claude, ..."</em> eerst? Dan krijgt Claude direct als eerste het woord. Druk op <strong>Spatiebalk</strong> om te onderbreken.',
      chips: [
        {
          label: "Monolith vs. microservices",
          prompt: "Moeten we voor onze MVP eerst een monolith bouwen of direct microservices opzetten?",
        },
        {
          label: "Claude eerst: risico van AI-agents",
          prompt: "Claude, wat is het grootste risico als we AI-agents autonoom klantvragen laten beantwoorden?",
        },
        {
          label: "Snelheid vs. betrouwbaarheid",
          prompt: "Hoe prioriteren we snelheid versus betrouwbaarheid bij een kleine software-release?",
        },
      ],
    },
    boardroom: {
      badge: "AI Advisory Board · Live Call",
      title: "Run a decision past your AI board",
      desc: 'Hit <strong>Enter</strong> or turn on your <strong>Mic</strong> (English). Say <em>"Maya, ..."</em> or <em>"Daniel, ..."</em> to give one of them the floor. They answer you first, then challenge each other. Press <strong>Spacebar</strong> or just start talking to interrupt.',
      chips: [
        {
          label: "Launch in Germany next quarter?",
          prompt: "Maya, Daniel, should we launch in Germany next quarter? Give me your honest take.",
        },
        {
          label: "Daniel first: hire 5 sales reps?",
          prompt: "Daniel, Maya wants to hire five sales reps this quarter. Can we afford it?",
        },
        {
          label: "Maya first: raise prices 20%?",
          prompt: "Maya, should we raise our prices by twenty percent next month?",
        },
      ],
    },
    gta_vi: {
      badge: "GTA VI · Vice City Live Call",
      title: "Talk live with Jason & Lucia",
      desc: 'Hit <strong>Enter</strong> or turn on your <strong>Mic</strong> (English) to jump right in. Say <em>"Lucia, ..."</em> or <em>"Jason, ..."</em> to give them the floor first. Press <strong>Spacebar</strong> anytime to interrupt.',
      chips: [
        {
          label: "Helpdesk: what should I do next?",
          prompt: "Jason, Lucia, I'm stuck. Based on where I'm at in the game, what should I do next?",
        },
        {
          label: "Ocean Beach vault job tonight?",
          prompt: "Alright you two, Vice City PD is swarming Ocean Beach—how do we pull off the vault job tonight?",
        },
        {
          label: "Lucia first: getaway car debate",
          prompt: "Lucia, Jason says your getaway car is way too loud for Wynwood. Settle this right now.",
        },
        {
          label: "Jason first: heat on the causeway",
          prompt: "Jason, the cops locked down the bridge—do we ditch the car or punch straight through?",
        },
      ],
    },
  };

  const state = {
    ws: null,
    connected: false,
    isBusy: false,
    activeSpeaker: null,
    activePhase: null, // "thinking" | "preparing" | "speaking" | null
    messageCount: 0,
    unreadCount: 0,
    chatOpen: true,
    cameraOn: true,
    webcamStream: null,
    ttsMuted: false,
    autoFlow: true,
    scenario: "gta_vi",

    // Neurale TTS (edge-tts) + Web Audio API AnalyserNode lip-sync
    ttsLanguage: "en",
    ttsRateFactor: 1.05,
    ttsVoices: {
      gemini: "en-US-ChristopherNeural",
      claude: "en-US-JennyNeural",
      custom: "en-US-AriaNeural",
    },
    voiceCatalog: null,
    audioCtx: null,
    mediaElementSource: null,
    analyserNode: null,
    activeBlobUrl: null,
    activeFetchAbort: null,
    lipSyncRaf: null,
    browserVoices: [],

    currentSpeechTurnId: null,
    currentSpeakingAgent: null,
    speechWatchdog: null,

    // Live streaming-audio (PCM/MP3-blokken via WebSocket -> naadloos WebAudio)
    streamGain: null,
    streamAnalyser: null,
    pendingTurnId: null,
    finishedTurnIds: new Set(),

    // Hands-free STT (Auto-Flow microfoon) + live audio-niveaumeter
    micModeActive: false,
    recognition: null,
    isRecognizing: false,
    sttSilenceTimer: null,
    sttAccumulatedText: "",
    sttLastText: "",
    sttPausedForAgents: false,
    micStream: null,
    micAnalyser: null,
    micMeterRaf: null,

    voiceBargeIn: localStorage.getItem("roundtable.voiceBargeIn") !== "0",
    sttResultOffset: 0,
    reconnectTimer: null,
    userPulseTimer: null,
    sessionStart: Date.now(),
    settings: {},
    participantsById: {},
  };

  const avatarStage = new window.RoundtableAvatarStage();

  // DOM-referenties
  const connectionDot = document.getElementById("connectionDot");
  const connectionLabel = document.getElementById("connectionLabel");
  const meetingTimer = document.getElementById("meetingTimer");
  const panelModeBadge = document.getElementById("panelModeBadge");
  const avatarModeBadge = document.getElementById("avatarModeBadge");
  const scenarioSelect = document.getElementById("scenarioSelect");
  const modalScenarioSelect = document.getElementById("modalScenarioSelect");
  const rulesPillLabel = document.getElementById("rulesPillLabel");
  const cavemanPill = document.getElementById("cavemanPill");
  const cavemanRulesList = document.getElementById("cavemanRulesList");

  const emptyBadge = document.getElementById("emptyBadge");
  const emptyTitle = document.getElementById("emptyTitle");
  const emptyDesc = document.getElementById("emptyDesc");
  const starterPromptsEl = document.getElementById("starterPrompts");

  const btnTurnGeminiLabel = document.getElementById("btnTurnGeminiLabel");
  const btnTurnClaudeLabel = document.getElementById("btnTurnClaudeLabel");

  const themeToggleBtn = document.getElementById("themeToggleBtn");
  const themeLabel = document.getElementById("themeLabel");

  const videoGrid = document.getElementById("videoGrid");
  const webcamVideo = document.getElementById("webcam-user");
  const cameraOffOverlay = document.getElementById("cameraOffOverlay");
  const cameraOffLabel = document.getElementById("cameraOffLabel");

  const ttsAudioPlayer = document.getElementById("ttsAudioPlayer");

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
  const micLevelMeter = document.getElementById("micLevelMeter");
  const micLevelFill = document.getElementById("micLevelFill");
  const tileMicFill = document.getElementById("tileMicFill");
  const btnCamera = document.getElementById("btnCamera");
  const btnTtsMute = document.getElementById("btnTtsMute");
  const btnAutoFlow = document.getElementById("btnAutoFlow");
  const btnInterrupt = document.getElementById("btnInterrupt");
  const btnSettings = document.getElementById("btnSettings");
  const resetBtn = document.getElementById("resetBtn");

  const sttBanner = document.getElementById("sttBanner");
  const sttBannerText = document.getElementById("sttBannerText");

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

  const selectVoiceEngine = document.getElementById("selectVoiceEngine");
  const selectAvatarEngine = document.getElementById("selectAvatarEngine");
  const inputAvatarWorkerUrl = document.getElementById("inputAvatarWorkerUrl");
  const btnTestColab = document.getElementById("btnTestColab");
  const colabTestResult = document.getElementById("colabTestResult");

  const toastContainer = document.getElementById("toastContainer");

  // =========================================================================
  // 1. Live Webcam ("Jij"-tegel)
  // =========================================================================
  function updateCameraButtonUI() {
    btnCamera.classList.toggle("is-on", state.cameraOn);
    btnCamera.classList.toggle("is-muted", !state.cameraOn);
    btnCamera.querySelector(".cam-on-icon").classList.toggle("hidden", !state.cameraOn);
    btnCamera.querySelector(".cam-off-icon").classList.toggle("hidden", state.cameraOn);
  }

  async function startWebcam() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      state.cameraOn = false;
      webcamVideo.classList.add("hidden");
      cameraOffOverlay.classList.remove("hidden");
      cameraOffLabel.textContent = "Webcam niet ondersteund";
      updateCameraButtonUI();
      return;
    }

    try {
      const stream = await navigator.mediaDevices.getUserMedia({ video: true, audio: false });
      state.webcamStream = stream;
      webcamVideo.srcObject = stream;
      webcamVideo.classList.remove("hidden");
      cameraOffOverlay.classList.add("hidden");
      state.cameraOn = true;
      updateCameraButtonUI();
    } catch {
      state.cameraOn = false;
      webcamVideo.srcObject = null;
      webcamVideo.classList.add("hidden");
      cameraOffOverlay.classList.remove("hidden");
      cameraOffLabel.textContent = "Camera uit / geen toegang";
      updateCameraButtonUI();
    }
  }

  function stopWebcam() {
    if (state.webcamStream) {
      state.webcamStream.getTracks().forEach((track) => track.stop());
      state.webcamStream = null;
    }
    webcamVideo.srcObject = null;
    webcamVideo.classList.add("hidden");
    cameraOffOverlay.classList.remove("hidden");
    cameraOffLabel.textContent = "Camera uit";
    state.cameraOn = false;
    updateCameraButtonUI();
  }

  btnCamera.addEventListener("click", () => {
    if (state.cameraOn) {
      stopWebcam();
    } else {
      startWebcam();
    }
  });

  // =========================================================================
  // Theme & Auto-Flow voorkeur (localStorage)
  // =========================================================================
  function applyTheme(theme) {
    const resolved = theme === "light" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", resolved);
    themeLabel.textContent = resolved === "light" ? "Licht" : "Donker";
    try {
      localStorage.setItem(THEME_KEY, resolved);
    } catch {}
  }

  function initPreferences() {
    let savedTheme = "dark";
    let savedAutoFlow = "true";
    try {
      savedTheme = localStorage.getItem(THEME_KEY) || "dark";
      savedAutoFlow = localStorage.getItem(AUTOFLOW_KEY);
    } catch {}
    applyTheme(savedTheme === "light" ? "light" : "dark");
    state.autoFlow = savedAutoFlow === null ? true : savedAutoFlow === "true";
    syncAutoFlowUI();
  }

  function syncAutoFlowUI() {
    btnAutoFlow.classList.toggle("is-on", state.autoFlow);
    btnAutoFlow.classList.toggle("is-muted", !state.autoFlow);
    messageInput.placeholder = state.autoFlow
      ? "Typ bericht (Enter = stuur + Auto-Flow)..."
      : "Typ bericht (Enter = verstuur)...";
  }

  themeToggleBtn.addEventListener("click", () => {
    const current = document.documentElement.getAttribute("data-theme");
    applyTheme(current === "light" ? "dark" : "light");
  });

  btnAutoFlow.addEventListener("click", () => {
    state.autoFlow = !state.autoFlow;
    try {
      localStorage.setItem(AUTOFLOW_KEY, String(state.autoFlow));
    } catch {}
    syncAutoFlowUI();
    showToast(
      state.autoFlow
        ? "Auto-Flow AAN: Enter of 1,1s spraakstilte start automatisch de ronde."
        : "Auto-Flow UIT: geef handmatig beurten via de balk."
    );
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
    }, 3800);
  }

  // =========================================================================
  // Audio Engine (Exacte `playing` / `ended` sync + AnalyserNode + Piste 1/2)
  // =========================================================================
  function ensureAudioGraph() {
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) return null;
    if (!state.audioCtx) {
      state.audioCtx = new AudioCtx();
    }
    if (state.audioCtx.state === "suspended") {
      state.audioCtx.resume().catch(() => {});
    }
    if (!state.mediaElementSource && ttsAudioPlayer) {
      try {
        state.mediaElementSource = state.audioCtx.createMediaElementSource(ttsAudioPlayer);
        state.analyserNode = state.audioCtx.createAnalyser();
        state.analyserNode.fftSize = 256;
        state.analyserNode.smoothingTimeConstant = 0.65;
        state.mediaElementSource.connect(state.analyserNode);
        state.analyserNode.connect(state.audioCtx.destination);
      } catch {
        // Fallback zonder analyser als browser hem weigert
      }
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

  function stopVisualizerLoop() {
    if (state.lipSyncRaf) {
      cancelAnimationFrame(state.lipSyncRaf);
      state.lipSyncRaf = null;
    }
  }

  function revokeActiveBlob() {
    if (state.activeBlobUrl) {
      URL.revokeObjectURL(state.activeBlobUrl);
      state.activeBlobUrl = null;
    }
  }

  function stopAllMedia() {
    if (state.speechWatchdog) {
      clearTimeout(state.speechWatchdog);
      state.speechWatchdog = null;
    }
    if (state.activeFetchAbort) {
      state.activeFetchAbort.abort();
      state.activeFetchAbort = null;
    }
    stopVisualizerLoop();

    if (ttsAudioPlayer) {
      ttsAudioPlayer.onplaying = null;
      ttsAudioPlayer.onended = null;
      ttsAudioPlayer.onerror = null;
      ttsAudioPlayer.pause();
      ttsAudioPlayer.removeAttribute("src");
      ttsAudioPlayer.load();
    }
    revokeActiveBlob();

    if ("speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }

    if (state.currentSpeechTurnId) state.finishedTurnIds.add(state.currentSpeechTurnId);
    if (state.pendingTurnId) state.finishedTurnIds.add(state.pendingTurnId);
    resetStreamPlayback();

    avatarStage.clearAll();
    state.currentSpeechTurnId = null;
    state.currentSpeakingAgent = null;
  }

  function confirmSpeechDone(turnId, reason = "ended") {
    if (state.speechWatchdog) {
      clearTimeout(state.speechWatchdog);
      state.speechWatchdog = null;
    }
    stopVisualizerLoop();

    if (!turnId || state.currentSpeechTurnId !== turnId) {
      return;
    }
    state.finishedTurnIds.add(turnId);
    if (streamPlayback.turnId === turnId) resetStreamPlayback();
    const prevSpeaker = state.currentSpeakingAgent;
    state.currentSpeechTurnId = null;
    state.currentSpeakingAgent = null;

    if (prevSpeaker) {
      avatarStage.setPlaying(prevSpeaker, false);
      avatarStage.stopVideo(prevSpeaker);
    }
    revokeActiveBlob();

    // Haal spreek-glow direct weg op het exacte `ended`-moment
    setTilePhase(prevSpeaker, "idle");
    sendPayload({ action: "speech_done", turn_id: turnId, reason });
  }

  function startAnalyserVisualizer(speakerId, turnId, synthetic = false, analyserOverride = null) {
    stopVisualizerLoop();
    const analyser = !synthetic ? analyserOverride || state.analyserNode : null;
    const buf = analyser ? new Uint8Array(analyser.fftSize) : null;
    const freq = analyser ? new Uint8Array(analyser.frequencyBinCount) : null;
    const binHz = analyser ? analyser.context.sampleRate / analyser.fftSize : 0;
    const band = (fromHz, toHz) => {
      const a = Math.max(1, Math.floor(fromHz / binHz));
      const b = Math.min(freq.length - 1, Math.ceil(toHz / binHz));
      let sum = 0;
      for (let i = a; i <= b; i++) sum += freq[i];
      return sum / ((b - a + 1) * 255);
    };

    const tick = (now) => {
      if (state.currentSpeechTurnId !== turnId) {
        avatarStage.setPlaying(speakerId, false);
        return;
      }
      let level = 0;
      if (analyser && buf) {
        analyser.getByteTimeDomainData(buf);
        let sumSq = 0;
        for (let i = 0; i < buf.length; i++) {
          const norm = (buf[i] - 128) / 128;
          sumSq += norm * norm;
        }
        level = Math.min(1, Math.sqrt(sumSq / buf.length) * 4.5);
        analyser.getByteFrequencyData(freq);
        avatarStage.setAudioFeatures(speakerId, {
          level,
          low: band(150, 900),
          mid: band(900, 2600),
          high: band(2600, 7500),
        });
      } else {
        const t = now * 0.001;
        level = 0.25 + 0.55 * Math.abs(Math.sin(t * 9.5) * Math.cos(t * 4.3));
        avatarStage.setAudioFeatures(speakerId, {
          level,
          low: 0.3 + 0.2 * Math.sin(t * 3.1),
          mid: 0.3 + 0.2 * Math.cos(t * 4.7),
          high: 0.15,
        });
      }
      avatarStage.setAudioLevel(speakerId, level);
      state.lipSyncRaf = requestAnimationFrame(tick);
    };

    avatarStage.setPlaying(speakerId, true);
    state.lipSyncRaf = requestAnimationFrame(tick);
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
    const isGta = state.scenario === "gta_vi" || state.scenario === "boardroom";
    const effLang = isGta ? "en" : state.ttsLanguage;
    const langPrefix = effLang === "en" ? "en" : "nl";
    utterance.lang = effLang === "en" ? "en-US" : "nl-NL";

    const matching = state.browserVoices.filter((v) => v.lang.toLowerCase().startsWith(langPrefix));
    if (matching.length > 0) {
      const idx = speakerId === "gemini" ? 0 : speakerId === "claude" ? 1 : 2;
      utterance.voice = matching[idx % matching.length];
    }

    utterance.pitch = speakerId === "gemini" ? 1.05 : speakerId === "claude" ? 0.88 : 0.98;
    utterance.rate = state.ttsRateFactor;

    // Exacte sync: spreek-rand + visualizer pas bij `onstart`
    utterance.onstart = () => {
      if (state.currentSpeechTurnId !== turnId) return;
      setTilePhase(speakerId, "speaking", entry.speaker_name);
      updateTileCaption(speakerId, entry.text);
      startAnalyserVisualizer(speakerId, turnId, true);
    };

    utterance.onend = () => confirmSpeechDone(turnId, "browser_ended");
    utterance.onerror = () => confirmSpeechDone(turnId, "browser_error");

    const fallbackMs = Math.max(6000, Math.min(28000, entry.text.length * 85 + 4500));
    state.speechWatchdog = setTimeout(() => confirmSpeechDone(turnId, "fallback_timeout"), fallbackMs);

    try {
      window.speechSynthesis.speak(utterance);
    } catch {
      confirmSpeechDone(turnId, "browser_exception");
    }
  }

  async function playColabVideoTurn(entry, turnId, avatarMedia, preCachedAudioUrl) {
    const speakerId = entry.speaker;
    const videoEl = avatarStage.getVideoElement(speakerId);
    if (!videoEl || !avatarMedia || !avatarMedia.video_url) {
      return false;
    }

    // Blijf op `Bereidt voor...` tot het `<video>`-element daadwerkelijk `playing` afgeeft
    setTilePhase(speakerId, "preparing", entry.speaker_name);
    videoEl.muted = state.ttsMuted;
    // Lokaal geproxiede `/api/avatar_media/{clip_id}.mp4` URL (same-origin, geen Localtunnel-blokkade!)
    videoEl.src = avatarMedia.video_url;
    videoEl.load();

    videoEl.onplaying = () => {
      if (state.currentSpeechTurnId !== turnId) return;
      avatarStage.setVideoMode(speakerId, true);
      setTilePhase(speakerId, "speaking", entry.speaker_name);
      updateTileCaption(speakerId, entry.text);
    };

    videoEl.onended = () => {
      confirmSpeechDone(turnId, "colab_video_ended");
    };

    videoEl.onerror = () => {
      avatarStage.stopVideo(speakerId);
      // Val ALTIJD terug op echte neurale edge-tts MP3 (nooit direct op robotstem!)
      playLocalNeuralAudio(entry, turnId, preCachedAudioUrl);
    };

    const fallbackMs = Math.max(8000, Math.min(42000, entry.text.length * 95 + 6500));
    state.speechWatchdog = setTimeout(() => confirmSpeechDone(turnId, "colab_video_timeout"), fallbackMs);

    try {
      await videoEl.play();
      return true;
    } catch {
      avatarStage.stopVideo(speakerId);
      return false;
    }
  }

  async function playLocalNeuralAudio(entry, turnId, preCachedAudioUrl = null) {
    const speakerId = entry.speaker;
    // Blijf op `Bereidt voor...` tijdens laden van MP3 (NOOIT vooraf animeren)
    setTilePhase(speakerId, "preparing", entry.speaker_name);

    const controller = new AbortController();
    state.activeFetchAbort = controller;
    let audioSrc = preCachedAudioUrl;

    try {
      if (!audioSrc) {
        const isGta = state.scenario === "gta_vi";
        const resp = await fetch("/api/tts", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          signal: controller.signal,
          body: JSON.stringify({
            text: entry.text,
            speaker: speakerId,
            voice: isGta ? null : state.ttsVoices[speakerId] || null,
            language: isGta ? "en" : state.ttsLanguage,
            scenario: state.scenario,
            rate: formatRateToEdgePercent(state.ttsRateFactor),
          }),
        });

        if (!resp.ok) throw new Error(`TTS_HTTP_${resp.status}`);
        const mp3Blob = await resp.blob();
        if (state.currentSpeechTurnId !== turnId) return;
        revokeActiveBlob();
        state.activeBlobUrl = URL.createObjectURL(mp3Blob);
        audioSrc = state.activeBlobUrl;
      }

      if (state.currentSpeechTurnId !== turnId) return;

      const ctx = ensureAudioGraph();
      if (ctx && ctx.state === "suspended") {
        await ctx.resume().catch(() => {});
      }

      ttsAudioPlayer.onplaying = () => {
        if (state.currentSpeechTurnId !== turnId) return;
        // Exacte sync: spreekring + visualizer pas bij native `<audio>` `playing`!
        setTilePhase(speakerId, "speaking", entry.speaker_name);
        updateTileCaption(speakerId, entry.text);
        startAnalyserVisualizer(speakerId, turnId, !state.analyserNode);
      };

      ttsAudioPlayer.onended = () => {
        confirmSpeechDone(turnId, "neural_ended");
      };

      ttsAudioPlayer.onerror = () => {
        if (state.currentSpeechTurnId !== turnId) return;
        // Als gecachte audio_url faalde, probeer eerst nog één keer /api/tts voordat we fallback gebruiken
        if (preCachedAudioUrl) {
          playLocalNeuralAudio(entry, turnId, null);
        } else {
          speakWithBrowserFallback(entry, turnId);
        }
      };

      ttsAudioPlayer.src = audioSrc;
      ttsAudioPlayer.muted = state.ttsMuted;

      const fallbackMs = Math.max(7000, Math.min(40000, entry.text.length * 95 + 5500));
      state.speechWatchdog = setTimeout(() => confirmSpeechDone(turnId, "audio_timeout"), fallbackMs);

      try {
        await ttsAudioPlayer.play();
      } catch (playErr) {
        if (playErr && playErr.name === "NotAllowedError") {
          showToast("Browser blokkeerde autoplay — klik één keer op de pagina om neurale stemmen te ontgrendelen.", "warning");
          confirmSpeechDone(turnId, "autoplay_blocked");
          return;
        }
        throw playErr;
      }
    } catch (err) {
      if (err && err.name === "AbortError") return;
      if (state.currentSpeechTurnId !== turnId) return;
      // Alleen terugvallen op browser Web Speech API als edge-tts zelf onbereikbaar is (offline / 503)
      speakWithBrowserFallback(entry, turnId);
    } finally {
      if (state.activeFetchAbort === controller) {
        state.activeFetchAbort = null;
      }
    }
  }

  async function handleAgentMediaTurn(entry, turnId, awaitSpeech, avatarMedia, preCachedAudioUrl) {
    const speakerId = entry.speaker;
    if (!awaitSpeech) {
      updateTileCaption(speakerId, entry.text);
      return;
    }

    state.currentSpeechTurnId = turnId;
    state.currentSpeakingAgent = speakerId;

    if (state.ttsMuted && !(avatarMedia && avatarMedia.video_url)) {
      updateTileCaption(speakerId, entry.text);
      const silentMs = Math.min(2200, Math.max(900, entry.text.length * 10));
      state.speechWatchdog = setTimeout(() => confirmSpeechDone(turnId, "muted"), silentMs);
      return;
    }

    // Piste 1: Lokaal geproxiede Colab MuseTalk MP4 (met ingebouwde edge-tts audio)
    if (avatarMedia && avatarMedia.video_url) {
      const ok = await playColabVideoTurn(entry, turnId, avatarMedia, preCachedAudioUrl);
      if (ok) return;
    }

    // Piste 2: Altijd eerst echte neurale edge-tts MP3 (reeds voorgecached op backend!)
    await playLocalNeuralAudio(entry, turnId, preCachedAudioUrl);
  }

  // =========================================================================
  // Live streaming-audio: backend stuurt PCM (Gemini TTS) of MP3 (edge-tts fallback)
  // in blokken; wij plannen ze naadloos achter elkaar in WebAudio. De spreekring en
  // avatar-animatie starten exact op het moment dat het eerste blok hoorbaar wordt.
  // =========================================================================
  const streamPlayback = {
    turnId: null,
    speaker: null,
    speakerName: "",
    nextTime: 0,
    sources: new Set(),
    ended: false,
    started: false,
    chain: Promise.resolve(),
    startTimer: null,
    endWatchdog: null,
    segments: [], // { start, dur } in AudioContext-tijd: om te weten hoeveel er echt gespeeld is
    receivedSeconds: 0,
  };

  // Hoeveel seconden van de huidige stroom zijn er al hoorbaar afgespeeld?
  function streamPlayedSeconds() {
    const ctx = state.audioCtx;
    if (!ctx) return 0;
    let played = 0;
    for (const seg of streamPlayback.segments) {
      played += Math.min(seg.dur, Math.max(0, ctx.currentTime - seg.start));
    }
    return played;
  }

  function ensureStreamGraph() {
    const ctx = ensureAudioGraph();
    if (!ctx) return null;
    if (!state.streamGain) {
      state.streamGain = ctx.createGain();
      state.streamAnalyser = ctx.createAnalyser();
      state.streamAnalyser.fftSize = 256;
      state.streamAnalyser.smoothingTimeConstant = 0.5;
      // Analyser vóór de volumeregeling: de avatar beweegt ook mee als de stem gedempt is.
      state.streamAnalyser.connect(state.streamGain);
      state.streamGain.connect(ctx.destination);
    }
    state.streamGain.gain.value = state.ttsMuted ? 0 : 1;
    return ctx;
  }

  function resetStreamPlayback() {
    if (streamPlayback.startTimer) clearTimeout(streamPlayback.startTimer);
    if (streamPlayback.endWatchdog) clearTimeout(streamPlayback.endWatchdog);
    streamPlayback.sources.forEach((src) => {
      src.onended = null;
      try {
        src.stop();
      } catch {
        // al gestopt
      }
    });
    streamPlayback.sources.clear();
    streamPlayback.turnId = null;
    streamPlayback.speaker = null;
    streamPlayback.nextTime = 0;
    streamPlayback.ended = false;
    streamPlayback.started = false;
    streamPlayback.chain = Promise.resolve();
    streamPlayback.startTimer = null;
    streamPlayback.endWatchdog = null;
    streamPlayback.segments = [];
    streamPlayback.receivedSeconds = 0;
  }

  function base64ToBytes(b64) {
    const bin = atob(b64);
    const out = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
    return out;
  }

  function beginStreamTurn(data) {
    if (streamPlayback.turnId === data.turn_id) return true;
    if (state.finishedTurnIds.has(data.turn_id)) return false;
    if (state.currentSpeechTurnId && state.currentSpeechTurnId !== data.turn_id) {
      stopAllMedia();
    }
    resetStreamPlayback();
    streamPlayback.turnId = data.turn_id;
    streamPlayback.speaker = data.speaker;
    streamPlayback.speakerName = data.speaker_name || "";
    state.currentSpeechTurnId = data.turn_id;
    state.currentSpeakingAgent = data.speaker;
    return true;
  }

  function scheduleStreamBuffer(turnId, buffer) {
    const ctx = state.audioCtx;
    if (!ctx || streamPlayback.turnId !== turnId) return;
    // Kleine jitterbuffer bij het eerste blok: Gemini Live streamt ~realtime, zo vermijden we haperingen.
    const lead = streamPlayback.started ? 0.04 : 0.22;
    const startAt = Math.max(ctx.currentTime + lead, streamPlayback.nextTime);
    const src = ctx.createBufferSource();
    src.buffer = buffer;
    src.connect(state.streamAnalyser);
    src.onended = () => {
      streamPlayback.sources.delete(src);
      maybeFinishStream(turnId);
    };
    src.start(startAt);
    streamPlayback.sources.add(src);
    streamPlayback.nextTime = startAt + buffer.duration;
    streamPlayback.segments.push({ start: startAt, dur: buffer.duration });
    if (!buffer.__counted) streamPlayback.receivedSeconds += buffer.duration;

    if (!streamPlayback.started) {
      streamPlayback.started = true;
      const delayMs = Math.max(0, (startAt - ctx.currentTime) * 1000);
      const speaker = streamPlayback.speaker;
      const name = streamPlayback.speakerName;
      streamPlayback.startTimer = setTimeout(() => {
        if (state.currentSpeechTurnId !== turnId) return;
        setTilePhase(speaker, "speaking", name);
        startAnalyserVisualizer(speaker, turnId, false, state.streamAnalyser);
      }, delayMs);
    }
  }

  function handleAudioChunk(data) {
    if (!data.turn_id || !data.data) return;
    if (!beginStreamTurn(data)) return;
    const ctx = ensureStreamGraph();
    if (!ctx) return;
    if (ctx.state === "suspended") ctx.resume().catch(() => {});
    const turnId = data.turn_id;
    const bytes = base64ToBytes(data.data);

    if (data.format === "pcm_s16le") {
      const samples = new Int16Array(bytes.buffer, 0, Math.floor(bytes.byteLength / 2));
      const rate = Number(data.sample_rate) || 24000;
      const buffer = ctx.createBuffer(1, samples.length, rate);
      const channel = buffer.getChannelData(0);
      for (let i = 0; i < samples.length; i++) channel[i] = samples[i] / 32768;
      streamPlayback.receivedSeconds += buffer.duration;
      buffer.__counted = true;
      streamPlayback.chain = streamPlayback.chain.then(() => scheduleStreamBuffer(turnId, buffer));
    } else {
      streamPlayback.chain = streamPlayback.chain.then(() =>
        ctx
          .decodeAudioData(bytes.buffer.slice(0))
          .then((buffer) => scheduleStreamBuffer(turnId, buffer))
          .catch(() => {})
      );
    }
  }

  function maybeFinishStream(turnId) {
    if (
      streamPlayback.turnId === turnId &&
      streamPlayback.ended &&
      streamPlayback.sources.size === 0
    ) {
      confirmSpeechDone(turnId, "stream_ended");
    }
  }

  function handleAudioEnd(data) {
    if (streamPlayback.turnId !== data.turn_id) return;
    const turnId = data.turn_id;
    streamPlayback.chain.then(() => {
      if (streamPlayback.turnId !== turnId) return;
      streamPlayback.ended = true;
      const ctx = state.audioCtx;
      const remainingMs = ctx ? Math.max(0, (streamPlayback.nextTime - ctx.currentTime) * 1000) : 0;
      streamPlayback.endWatchdog = setTimeout(
        () => confirmSpeechDone(turnId, "stream_watchdog"),
        remainingMs + 2500
      );
      maybeFinishStream(turnId);
    });
  }

  // Ontgrendel WebAudio bij de eerste klik/toets (autoplay-beleid van browsers).
  ["pointerdown", "keydown"].forEach((evt) =>
    document.addEventListener(evt, () => ensureStreamGraph(), { once: true, capture: true })
  );

  // =========================================================================
  // Hands-Free Auto-Flow Microfoon + Live Niveaumeter + Volledige Foutmeldingen
  // =========================================================================
  async function startMicLevelMeter() {
    stopMicLevelMeter();
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true, video: false });
      state.micStream = stream;
      const ctx = ensureAudioGraph();
      if (!ctx) return;

      const source = ctx.createMediaStreamSource(stream);
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 256;
      analyser.smoothingTimeConstant = 0.55;
      source.connect(analyser);
      state.micAnalyser = analyser;

      if (micLevelMeter) micLevelMeter.classList.remove("hidden");
      const data = new Uint8Array(analyser.fftSize);

      const updateMeter = () => {
        if (!state.micAnalyser || !state.micModeActive) return;
        state.micAnalyser.getByteTimeDomainData(data);
        let sumSq = 0;
        for (let i = 0; i < data.length; i++) {
          const norm = (data[i] - 128) / 128;
          sumSq += norm * norm;
        }
        const rms = Math.sqrt(sumSq / data.length);
        const pct = Math.min(100, Math.max(6, Math.round(rms * 420)));
        if (micLevelFill) micLevelFill.style.height = `${pct}%`;
        if (tileMicFill) tileMicFill.style.width = `${pct}%`;
        state.micMeterRaf = requestAnimationFrame(updateMeter);
      };
      state.micMeterRaf = requestAnimationFrame(updateMeter);
    } catch (err) {
      const errMsg =
        err && err.name === "NotAllowedError"
          ? "Microfoontoegang geweigerd door browser. Sta microfoon toe in de adresbalk."
          : err && err.name === "NotFoundError"
          ? "Geen microfoon gevonden op deze MacBook."
          : `Kon microfoon-audio niet openen: ${err ? err.message : "onbekende fout"}`;
      showSttError(errMsg);
    }
  }

  function stopMicLevelMeter() {
    if (state.micMeterRaf) {
      cancelAnimationFrame(state.micMeterRaf);
      state.micMeterRaf = null;
    }
    if (state.micStream) {
      state.micStream.getTracks().forEach((track) => track.stop());
      state.micStream = null;
    }
    state.micAnalyser = null;
    if (micLevelFill) micLevelFill.style.height = "6%";
    if (tileMicFill) tileMicFill.style.width = "0%";
    if (micLevelMeter) micLevelMeter.classList.add("hidden");
  }

  function showSttError(message, fatal = false) {
    sttBanner.classList.remove("hidden");
    sttBanner.classList.add("is-error");
    sttBannerText.textContent = message;
    showToast(message, "error");
    if (fatal) {
      state.micModeActive = false;
      btnMic.classList.remove("is-recording");
      stopMicLevelMeter();
    }
  }

  function clearSttSilenceTimer() {
    if (state.sttSilenceTimer) {
      clearTimeout(state.sttSilenceTimer);
      state.sttSilenceTimer = null;
    }
  }

  function flushSpokenTranscript() {
    clearSttSilenceTimer();
    const spoken = state.sttAccumulatedText.trim();
    state.sttAccumulatedText = "";
    state.sttLastText = "";
    state.sttDropWords = 0;
    if (!spoken) return;

    // Volgende uiting begint na wat we nu verstuurd hebben. Is het laatste stuk nog niet
    // afgerond, dan blijven we erin lezen en slaan we alleen de al verstuurde woorden over
    // (anders ging alles wat je meteen daarna zei verloren).
    const res = state.sttLastResults;
    const count = res ? res.length : state.sttResultCount || 0;
    const last = res && count ? res[count - 1] : null;
    if (last && !last.isFinal && last[0]) {
      state.sttResultOffset = count - 1;
      state.sttSkipWords = last[0].transcript.trim().split(/\s+/).filter(Boolean).length;
    } else {
      state.sttResultOffset = count || state.sttResultOffset;
      state.sttSkipWords = 0;
    }
    if (state.autoFlow && !state.voiceBargeIn) {
      state.sttPausedForAgents = true;
      stopRecognitionInstance();
    }
    submitUserMessage(spoken);
  }

  function stopRecognitionInstance() {
    clearSttSilenceTimer();
    if (state.recognition) {
      try {
        state.recognition.onend = null;
        state.recognition.onerror = null;
        state.recognition.onresult = null;
        state.recognition.stop();
      } catch {}
      state.recognition = null;
    }
    state.isRecognizing = false;
    sttBanner.classList.add("hidden");
    sttBanner.classList.remove("is-error");
  }

  function startRecognitionInstance() {
    const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SpeechRecognition) {
      showSttError(
        "Web Speech API (SpeechRecognition) wordt niet ondersteund door deze browser. Gebruik Google Chrome of Safari.",
        true
      );
      return;
    }

    if (state.isRecognizing || !state.micModeActive) return;
    if (state.isBusy && !state.voiceBargeIn) return;

    const recognition = new SpeechRecognition();
    const recLang =
      state.scenario === "gta_vi" || state.scenario === "boardroom" || state.ttsLanguage === "en" ? "en-US" : "nl-NL";
    recognition.lang = recLang;
    recognition.interimResults = true;
    recognition.continuous = true;
    recognition.maxAlternatives = 1;
    state.recognition = recognition;
    state.sttAccumulatedText = "";
    state.sttLastText = "";
    state.sttResultOffset = 0;
    state.sttSkipWords = 0;
    state.sttLastResults = null;

    recognition.onstart = () => {
      state.isRecognizing = true;
      sttBanner.classList.remove("is-error");
      sttBannerText.textContent = state.autoFlow
        ? `Microfoon actief (${recLang}) — spreek vrijuit (1,1s stilte = automatisch versturen)...`
        : `Microfoon actief (${recLang}) — spreek je bericht in...`;
      sttBanner.classList.remove("hidden");
      setTilePhase("user", "speaking", "Jij");
    };

    recognition.onresult = (event) => {
      let combined = "";
      state.sttResultCount = event.results.length;
      state.sttLastResults = event.results;
      for (let i = state.sttResultOffset; i < event.results.length; i++) {
        const alt = event.results[i][0];
        if (alt && alt.transcript) {
          let t = alt.transcript;
          // Chrome blijft woorden toevoegen aan een onafgewerkt stuk: sla enkel over wat al verstuurd is.
          if (i === state.sttResultOffset && state.sttSkipWords) {
            t = t.trim().split(/\s+/).slice(state.sttSkipWords).join(" ");
          }
          combined += `${t} `;
        }
      }
      let cleaned = combined.replace(/\s+/g, " ").trim();
      // Na een onderbreking: de echo van hun stem vooraan in dezelfde uiting weglaten.
      if (state.sttDropWords) cleaned = cleaned.split(" ").slice(state.sttDropWords).join(" ");
      if (!cleaned) return;

      // Praten terwijl Jason/Lucia spreken = onderbreken (tenzij de mic hun eigen stem oppikt).
      if (state.currentSpeechTurnId || state.isBusy) {
        // Snelle stopwoorden: "wait", "stop", "hold on" of de naam van wie praat onderbreken meteen.
        const speakingName = (
          (state.participantsById[state.currentSpeakingAgent] || {}).name || ""
        ).split(/[\s/(]/)[0].toLowerCase();
        const quick = new RegExp(
          `\\b(wait|stop|hold on|hang on${speakingName ? `|${speakingName}` : ""})\\b`,
          "i"
        );
        if (state.voiceBargeIn && state.currentSpeechTurnId && quick.test(cleaned)) {
          triggerBargeIn();
          return; // de rest van je zin wordt daarna gewoon verder herkend en verstuurd
        }
        // Eén of twee losse woorden ("Lucia") nooit als echo weggooien: wacht op meer.
        if (cleaned.split(/\s+/).filter(Boolean).length < 3) return;
        if (looksLikeAgentEcho(cleaned)) {
          state.sttResultOffset = event.results.length;
          state.sttDropWords = 0;
          return;
        }
        const words = cleaned.split(/\s+/).filter(Boolean);
        if (!state.voiceBargeIn || words.length < 2) return;
        // Alleen echo weglaten als je zin begint met een LETTERLIJK stuk van wat de spreker net
        // zei (minstens 3 woorden na elkaar). Losse woorden als "I" of "you" blijven staan.
        const norm = (w) => w.toLowerCase().replace(/[^a-z0-9']/g, "");
        const lastIdx = event.results.length - 1;
        const lastText = ((event.results[lastIdx][0] || {}).transcript || "").replace(/\s+/g, " ").trim();
        const skipHere = lastIdx === state.sttResultOffset ? state.sttSkipWords || 0 : 0;
        const lastWords = lastText.split(" ").filter(Boolean).slice(skipHere);
        const spoken = subtitleHeardText().split(/\s+/).map(norm).filter(Boolean).slice(-40).join(" ");
        let drop = 0;
        for (let k = Math.min(lastWords.length - 1, 12); k >= 3; k--) {
          const phrase = lastWords.slice(0, k).map(norm).filter(Boolean).join(" ");
          if (phrase && ` ${spoken} `.includes(` ${phrase} `)) {
            drop = k;
            break;
          }
        }
        if (drop) {
          // Echo vooraan in de laatste uiting: alleen die uiting telt nog, zonder de echo.
          if (lastIdx !== state.sttResultOffset) state.sttSkipWords = 0;
          state.sttResultOffset = lastIdx;
          state.sttDropWords = drop;
          cleaned = lastWords.slice(drop).join(" ");
        }
        triggerBargeIn();
        if (!cleaned) return;
      }

      avatarStage.noteUserSpeech();
      sttBanner.classList.remove("is-error");
      state.sttAccumulatedText = cleaned;
      sttBannerText.textContent = `"${cleaned}"`;
      messageInput.value = cleaned;
      autoResizeInput();

      // Reset de 1,1s stilte-timer betrouwbaar bij elke herkende verandering
      if (cleaned !== state.sttLastText) {
        state.sttLastText = cleaned;
        clearSttSilenceTimer();
        if (state.autoFlow) {
          state.sttSilenceTimer = setTimeout(() => {
            flushSpokenTranscript();
          }, silenceDelayFor(cleaned));
        }
      }
    };

    recognition.onerror = (event) => {
      const code = event.error || "unknown";
      if (code === "not-allowed" || code === "service-not-allowed") {
        showSttError(
          "Microfoon geblokkeerd (not-allowed). Sta microfoontoegang toe in Chrome/Safari en klik opnieuw op Mic.",
          true
        );
        stopRecognitionInstance();
      } else if (code === "audio-capture") {
        showSttError(
          "Geen audio-invoer (audio-capture). Controleer je MacBook microfoon-instellingen.",
          true
        );
        stopRecognitionInstance();
      } else if (code === "network") {
        showSttError(
          "Spraakherkenning netwerkfout (network). Brave/offline blokkeert Web Speech API — gebruik Chrome of Safari.",
          true
        );
        stopRecognitionInstance();
      } else if (code === "no-speech") {
        sttBanner.classList.remove("hidden");
        sttBannerText.textContent = `Geen spraak gehoord (${recLang}) — spreek dichter bij je mic (check het groene balkje)...`;
      } else if (code !== "aborted") {
        showSttError(`Spraakherkenning fout: ${code}`, false);
      }
    };

    recognition.onend = () => {
      state.isRecognizing = false;
      state.recognition = null;
      if (!state.isBusy) setTilePhase("user", "idle");

      if (state.sttAccumulatedText.trim()) {
        flushSpokenTranscript();
        return;
      }

      if (state.micModeActive && (state.voiceBargeIn || (!state.isBusy && !state.sttPausedForAgents))) {
        setTimeout(() => startRecognitionInstance(), 320);
      } else if (!sttBanner.classList.contains("is-error")) {
        sttBanner.classList.add("hidden");
      }
    };

    try {
      recognition.start();
    } catch (err) {
      state.isRecognizing = false;
      showSttError(`Kon spraakherkenning niet starten: ${err ? err.message : "fout"}`, false);
    }
  }

  // Echo-filter: woorden die (grotendeels) in de ondertitel van de spreker staan, komen via
  // je speakers terug in de microfoon en mogen geen onderbreking veroorzaken.
  function looksLikeAgentEcho(text) {
    // Echo = (bijna) alles wat de mic hoorde komt uit de laatste ~40 woorden die de spreker
    // hoorbaar zei. Hele woorden vergelijken: "you" telt niet als treffer in "your".
    const speaker = state.currentSpeakingAgent || state.activeSpeaker;
    const heard = subtitle.speaker === speaker ? subtitleHeardText() : "";
    const captionEl = speaker ? tileCaptions[speaker] : null;
    const source = (heard || (captionEl ? captionEl.textContent : "")).toLowerCase();
    const recent = new Set((source.match(/[a-z']+/g) || []).slice(-40));
    const words = (text.toLowerCase().match(/[a-z']+/g) || []).filter((w) => w.length > 2);
    if (!recent.size || words.length === 0) return false;
    const hits = words.filter((w) => recent.has(w)).length;
    return hits / words.length >= 0.75;
  }

  function toggleMicrophone() {
    ensureAudioGraph();
    if (state.micModeActive) {
      state.micModeActive = false;
      state.sttPausedForAgents = false;
      btnMic.classList.remove("is-recording");
      stopRecognitionInstance();
      stopMicLevelMeter();
      if (!state.isBusy) setTilePhase("user", "idle");
      showToast("Microfoon uitgeschakeld.");
    } else {
      state.micModeActive = true;
      state.sttPausedForAgents = false;
      btnMic.classList.add("is-recording");
      startMicLevelMeter();
      if (state.isBusy) {
        triggerBargeIn();
      }
      startRecognitionInstance();
    }
  }

  // =========================================================================
  // Barge-in (Onderbreken knop + Spatiebalk sneltoets)
  // =========================================================================
  function triggerBargeIn() {
    if (!state.isBusy && !state.currentSpeechTurnId) return;
    const speaker = state.currentSpeakingAgent || subtitle.speaker || null;
    const heard = subtitleHeardText();
    stopAllMedia();
    state.isBusy = false;
    setAllTilesIdle();
    syncControls();
    sendPayload({ action: "interrupt", speaker, heard_text: heard });
  }

  btnInterrupt.addEventListener("click", triggerBargeIn);

  document.addEventListener("keydown", (event) => {
    if (event.code !== "Space" || event.repeat) return;
    if (!settingsModal.classList.contains("hidden")) return;

    const target = event.target;
    const isTyping =
      target &&
      (target.tagName === "INPUT" ||
        target.tagName === "TEXTAREA" ||
        target.tagName === "SELECT" ||
        target.isContentEditable);
    if (isTyping) return;

    if (state.isBusy || state.currentSpeechTurnId) {
      event.preventDefault();
      triggerBargeIn();
    }
  });

  // =========================================================================
  // Tegel-fasen (Strict Sync: idle | thinking | preparing | speaking)
  // =========================================================================
  function setAllTilesIdle() {
    state.activeSpeaker = null;
    state.activePhase = null;
    Object.entries(participantCards).forEach(([id, card]) => {
      if (!card) return;
      card.classList.remove("is-speaking", "is-thinking", "is-preparing");
      const statusText = card.querySelector(".status-text");
      if (statusText) statusText.textContent = id === "user" ? statusLabel("ready") : statusLabel("listening");
    });
    hideSubtitle();
    activeBanner.classList.add("hidden");
  }

  // ---------------------------------------------------------------------------
  // Opname-layout: 16:9 (YouTube/LinkedIn) of 9:16 (TikTok/Shorts)
  // ---------------------------------------------------------------------------
  const STATUS_LABELS = {
    nl: { ready: "Gereed", listening: "Luistert", thinking: "Denkt na...", preparing: "Bereidt voor...", speaking: "Aan het woord" },
    en: { ready: "Ready", listening: "Listening...", thinking: "Thinking...", preparing: "Preparing...", speaking: "Speaking..." },
  };

  function currentLayout() {
    return document.documentElement.getAttribute("data-layout") === "tiktok" ? "tiktok" : "desktop";
  }

  function statusLabel(key) {
    return STATUS_LABELS[currentLayout() === "tiktok" ? "en" : "nl"][key];
  }

  function engineName(p) {
    const model = String(p.model || "").toLowerCase();
    if (p.mode === "live") return "Gemini Live";
    if (/claude|haiku|sonnet|opus/.test(model)) return "Claude";
    if (model.includes("gemini")) return "Gemini";
    if (p.mode === "mock") return "Demo";
    return MODE_LABELS[p.mode] || p.mode || "AI";
  }

  function applyBadgeLayout() {
    const rec = currentLayout() === "tiktok";
    document.querySelectorAll(".ai-badge").forEach((el) => {
      const text = rec ? el.dataset.rec : el.dataset.desktop;
      if (text) el.textContent = text;
    });
  }

  function refreshStatusLabels() {
    Object.entries(participantCards).forEach(([id, card]) => {
      if (!card) return;
      const st = card.querySelector(".status-text");
      if (!st) return;
      if (card.classList.contains("is-speaking")) st.textContent = statusLabel("speaking");
      else if (card.classList.contains("is-thinking")) st.textContent = statusLabel("thinking");
      else if (card.classList.contains("is-preparing")) st.textContent = statusLabel("preparing");
      else st.textContent = id === "user" ? statusLabel("ready") : statusLabel("listening");
    });
  }

  function updateRecConcept() {
    const el = document.getElementById("recConcept");
    if (el) {
      el.textContent =
        state.scenario === "gta_vi" ? "GTA VI AI COMPANION" : state.scenario === "boardroom" ? "AI ADVISORY BOARD" : "AI PANEL";
    }
    const disclaimer = document.getElementById("recDisclaimer");
    if (disclaimer) disclaimer.classList.toggle("hidden", state.scenario !== "gta_vi");
  }

  function applyLayout(layout) {
    const next = layout === "tiktok" ? "tiktok" : "desktop";
    document.documentElement.setAttribute("data-layout", next);
    try {
      localStorage.setItem("roundtable.layout", next);
    } catch (e) {}
    const url = new URL(location.href);
    url.searchParams.set("layout", next);
    history.replaceState(null, "", url);
    const label = document.getElementById("layoutLabel");
    if (label) label.textContent = next === "tiktok" ? "16:9" : "9:16";
    applyBadgeLayout();
    refreshStatusLabels();
    updateRecConcept();
    if (avatarStage && avatarStage.setLayout) avatarStage.setLayout(next);
  }

  function setTilePhase(speakerId, phase, speakerName = null) {
    if (!speakerId || phase === "idle") {
      if (speakerId && participantCards[speakerId]) {
        const card = participantCards[speakerId];
        card.classList.remove("is-speaking", "is-thinking", "is-preparing");
        const st = card.querySelector(".status-text");
        if (st) st.textContent = speakerId === "user" ? statusLabel("ready") : statusLabel("listening");
      } else {
        setAllTilesIdle();
      }
      return;
    }

    state.activeSpeaker = speakerId;
    state.activePhase = phase;

    Object.entries(participantCards).forEach(([id, card]) => {
      if (!card) return;
      const isTarget = id === speakerId;
      // Alleen bij `speaking` (exact vanaf `playing` event!) krijgt de tegel de gekleurde Teams-rand + schaling
      card.classList.toggle("is-speaking", isTarget && phase === "speaking");
      card.classList.toggle("is-thinking", isTarget && phase === "thinking");
      card.classList.toggle("is-preparing", isTarget && phase === "preparing");

      const statusText = card.querySelector(".status-text");
      if (statusText) {
        if (!isTarget) {
          statusText.textContent = id === "user" ? statusLabel("ready") : statusLabel("listening");
        } else if (phase === "thinking") {
          statusText.textContent = statusLabel("thinking");
        } else if (phase === "preparing") {
          statusText.textContent = statusLabel("preparing");
        } else {
          statusText.textContent = statusLabel("speaking");
        }
      }
    });

    activeBanner.classList.remove("gemini", "claude", "custom");
    if (speakerId !== "user") {
      const pInfo = state.participantsById[speakerId];
      const label = speakerName || (pInfo ? pInfo.name : speakerId);
      activeBanner.classList.add(speakerId);
      if (phase === "thinking") {
        activeBannerText.textContent = `${label} denkt na... (Spatiebalk = onderbreken)`;
      } else if (phase === "preparing") {
        activeBannerText.textContent = `${label} bereidt stem/video voor...`;
      } else {
        activeBannerText.textContent = `${label} is aan het woord (Spatiebalk = onderbreken)`;
      }
      activeBanner.classList.remove("hidden");
    } else {
      activeBanner.classList.add("hidden");
    }
  }

  // ---------------------------------------------------------------------------
  // TV-ondertiteling: max. 2 lijnen onderaan de tegel, die verspringen op het ritme
  // van de stem. Bij Gemini Live komt de tekst sneller binnen dan de audio speelt;
  // we tonen daarom alleen wat er (ongeveer) al hoorbaar gezegd is.
  // ---------------------------------------------------------------------------
  const SUB_CPS = 15; // tekens per seconde als we de audio niet kunnen volgen
  const subtitle = {
    speaker: null,
    mode: "clock", // "audio" (volgt de stroom), "clock" (op tijd), "tail" (jouw eigen zin)
    turnId: null,
    text: "",
    map: [[0, 0]], // [ontvangen audio-seconden, ontvangen tekens]
    startedAt: 0,
    updatedAt: 0,
    endedAt: 0,
    shown: "",
    timer: null,
  };

  function subtitleCapacity(el) {
    const tile = el.closest(".video-tile");
    const width = (tile ? tile.clientWidth : 480) * 0.86;
    const fs = parseFloat(getComputedStyle(el).fontSize) || 14;
    return Math.max(36, Math.floor(width / (fs * 0.52)) * 2 - 4);
  }

  function paginate(text, cap) {
    const pages = [];
    let cur = "";
    let end = 0;
    const words = text.split(/\s+/).filter(Boolean);
    words.forEach((w) => {
      const next = cur ? `${cur} ${w}` : w;
      // Nieuwe pagina als het vol is, of na een zinseinde als de pagina al goed gevuld is.
      if (cur && (next.length > cap || (/[.!?]["']?$/.test(cur) && cur.length > cap * 0.55))) {
        pages.push({ text: cur, end });
        cur = w;
      } else {
        cur = next;
      }
      end += w.length + 1;
    });
    if (cur) pages.push({ text: cur, end });
    return pages;
  }

  function subtitleRevealed(now) {
    if (subtitle.mode === "tail") return subtitle.text.length;
    if (subtitle.mode === "audio" && streamPlayback.turnId === subtitle.turnId) {
      const played = streamPlayedSeconds();
      const map = subtitle.map;
      for (let i = 1; i < map.length; i++) {
        if (played <= map[i][0]) {
          const [a0, c0] = map[i - 1];
          const [a1, c1] = map[i];
          return c0 + ((c1 - c0) * (played - a0)) / Math.max(0.001, a1 - a0);
        }
      }
      // Tekst loopt achter op de audio: houd het bij met het normale spreektempo.
      const [aLast, cLast] = map[map.length - 1];
      return cLast + (played - aLast) * SUB_CPS;
    }
    if (subtitle.mode === "audio") return subtitle.text.length; // stroom is afgelopen
    return ((now - subtitle.startedAt) / 1000) * SUB_CPS;
  }

  // Wat heeft de huidige spreker al hoorbaar gezegd? (voor onderbreken)
  function subtitleHeardText() {
    if (!subtitle.speaker || subtitle.speaker === "user") return "";
    const n = Math.min(subtitle.text.length, Math.round(subtitleRevealed(performance.now())));
    const cut = subtitle.text.slice(0, n);
    return n < subtitle.text.length ? cut.replace(/\s+\S*$/, "") : cut;
  }

  function hideSubtitle() {
    if (subtitle.timer) clearInterval(subtitle.timer);
    subtitle.timer = null;
    subtitle.speaker = null;
    subtitle.shown = "";
    Object.values(tileCaptions).forEach((el) => el && el.classList.add("hidden"));
  }

  function renderSubtitle() {
    const el = subtitle.speaker ? tileCaptions[subtitle.speaker] : null;
    if (!el) return hideSubtitle();
    const now = performance.now();
    const revealed = Math.min(subtitle.text.length, subtitleRevealed(now));
    const done = revealed >= subtitle.text.length - 1;
    if (done && !subtitle.endedAt) subtitle.endedAt = now;
    const linger = subtitle.mode === "tail" ? 3200 : 1400;
    if (subtitle.endedAt && now - Math.max(subtitle.endedAt, subtitle.updatedAt) > linger) return hideSubtitle();
    if (!done) subtitle.endedAt = 0;

    const pages = paginate(subtitle.text, subtitleCapacity(el));
    if (!pages.length || revealed <= 0) {
      el.classList.add("hidden");
      return;
    }
    const page = subtitle.mode === "tail" ? pages[pages.length - 1] : pages.find((p) => p.end >= revealed) || pages[pages.length - 1];
    if (page.text !== subtitle.shown) {
      subtitle.shown = page.text;
      el.textContent = page.text;
    }
    el.classList.remove("hidden");
  }

  function updateTileCaption(speakerId, text) {
    if (!speakerId || !text) return;
    const clean = String(text).replace(/\s+/g, " ").trim();
    const followsStream = speakerId !== "user" && streamPlayback.turnId && streamPlayback.speaker === speakerId;
    const mode = speakerId === "user" ? "tail" : followsStream ? "audio" : "clock";
    const turnId = followsStream ? streamPlayback.turnId : null;
    const sameTrack =
      subtitle.speaker === speakerId &&
      subtitle.mode === mode &&
      subtitle.turnId === turnId &&
      (mode !== "clock" || clean.startsWith(subtitle.text.slice(0, 20)));
    if (!sameTrack) {
      Object.entries(tileCaptions).forEach(([id, el]) => el && id !== speakerId && el.classList.add("hidden"));
      subtitle.speaker = speakerId;
      subtitle.mode = mode;
      subtitle.turnId = turnId;
      subtitle.map = [[0, 0]];
      subtitle.startedAt = performance.now();
      subtitle.endedAt = 0;
      subtitle.shown = "";
    }
    subtitle.text = clean;
    subtitle.updatedAt = performance.now();
    if (mode === "audio") {
      const last = subtitle.map[subtitle.map.length - 1];
      const point = [streamPlayback.receivedSeconds, clean.length];
      if (point[0] > last[0] && point[1] >= last[1]) subtitle.map.push(point);
      else if (point[0] === last[0]) last[1] = Math.max(last[1], point[1]);
    }
    if (!subtitle.timer) subtitle.timer = setInterval(renderSubtitle, 90);
    renderSubtitle();
  }

  function pulseUserSpeaking(durationMs = 950) {
    if (state.activeSpeaker && state.activeSpeaker !== "user") return;
    if (state.userPulseTimer) clearTimeout(state.userPulseTimer);
    setTilePhase("user", "speaking", "Jij");
    state.userPulseTimer = setTimeout(() => {
      if (state.activeSpeaker === "user" && !state.isRecognizing) {
        setTilePhase("user", "idle");
      }
    }, durationMs);
  }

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
    btnInterrupt.disabled = !state.connected || (!state.isBusy && !state.currentSpeechTurnId);
    sendBtn.disabled = !state.connected;
    resetBtn.disabled = !state.connected;
  }

  function renderStarterPrompts(scenario) {
    const preset = STARTER_PRESETS[scenario] || STARTER_PRESETS.standard;
    if (emptyBadge) emptyBadge.textContent = preset.badge;
    if (emptyTitle) emptyTitle.textContent = preset.title;
    if (emptyDesc) emptyDesc.innerHTML = preset.desc;
    if (starterPromptsEl) {
      starterPromptsEl.innerHTML = "";
      preset.chips.forEach((chip) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "starter-chip";
        btn.textContent = chip.label;
        btn.addEventListener("click", () => submitUserMessage(chip.prompt));
        starterPromptsEl.appendChild(btn);
      });
    }
  }

  function applyScenarioUI(scenario) {
    const resolved = ["gta_vi", "boardroom"].includes(scenario) ? scenario : "standard";
    state.scenario = resolved;
    const isGta = resolved === "gta_vi";
    const isBoard = resolved === "boardroom";
    document.documentElement.setAttribute("data-scenario", resolved);

    if (scenarioSelect) {
      scenarioSelect.value = resolved;
      scenarioSelect.classList.toggle("is-gta", isGta);
    }
    if (modalScenarioSelect) {
      modalScenarioSelect.value = resolved;
    }
    if (rulesPillLabel) {
      rulesPillLabel.textContent = isGta ? "Vice City RP" : isBoard ? "Board rules" : "Caveman-regels";
    }
    if (btnTurnGeminiLabel) btnTurnGeminiLabel.textContent = isGta ? "Jason" : isBoard ? "Daniel" : "Gemini";
    if (btnTurnClaudeLabel) btnTurnClaudeLabel.textContent = isGta ? "Lucia" : isBoard ? "Maya" : "Claude";
    // Spelvoortgang hoort alleen bij het GTA-scenario.
    const btnProgressEl = document.getElementById("btnProgress");
    if (btnProgressEl) btnProgressEl.classList.toggle("hidden", !isGta);
    renderStarterPrompts(resolved);
    updateRecConcept();
  }

  function updatePanelAndAvatarBadges(data) {
    if (data.scenario) {
      applyScenarioUI(data.scenario);
    }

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
    } else if (pm === "live") {
      panelModeBadge.textContent = state.scenario === "boardroom" ? "Live AI · thinks + speaks" : "Gemini Live · denkt + spreekt";
      panelModeBadge.classList.add("live");
    } else {
      panelModeBadge.textContent = "Live modus";
      panelModeBadge.classList.add("live");
    }

    const isColab = data.avatar_mode === "colab";
    const voiceLabel =
      {
        live: "Gemini Live",
        kokoro: "Kokoro (lokaal)",
        gemini: "Gemini TTS",
      }[data.voice_engine] || "edge-tts";
    avatarModeBadge.textContent = isColab
      ? "Colab · Wav2Lip GPU"
      : state.scenario === "boardroom"
        ? "Live avatars"
        : `Live · ${voiceLabel}`;
    avatarModeBadge.classList.toggle("colab", isColab);

    let customActive = false;
    if (Array.isArray(data.participants)) {
      data.participants.forEach((p) => {
        state.participantsById[p.id] = p;
        const badge = document.getElementById(`mode-${p.id}`);
        if (badge) {
          const isLive = p.mode !== "mock";
          const modeLabel = MODE_LABELS[p.mode] || p.mode;
          // Kort en leesbaar in beeld; het volledige model staat in de tooltip.
          badge.textContent = modeLabel;
          badge.title = isLive && p.model ? `${modeLabel} · ${p.model}` : modeLabel;
          badge.classList.toggle("tag-live", isLive);
          badge.classList.toggle("tag-mock", !isLive);
        }

        const aiBadge = document.getElementById(`ai-badge-${p.id}`);
        if (aiBadge) {
          const shortName = (p.name || p.id).split("/")[0].replace(/\(.*?\)/g, "").trim();
          aiBadge.dataset.desktop = p.badge || `AI · ${shortName}`;
          // Opname (9:16): geen modelnaam in beeld, alleen wie het is; "LIVE AI VOICE" komt via CSS.
          aiBadge.dataset.rec = `AI · ${shortName}`;
          aiBadge.textContent = currentLayout() === "tiktok" ? aiBadge.dataset.rec : aiBadge.dataset.desktop;
        }

        const nameEl = document.getElementById(`name-${p.id}`);
        if (nameEl) {
          nameEl.textContent = p.name || p.id;
        }

        const roleEl = document.getElementById(`role-${p.id}`);
        if (roleEl && p.role) roleEl.textContent = `· ${p.role}`;

        if (p.avatar_url) {
          avatarStage.updatePortrait(p.id, p.avatar_url);
          const thumb = document.getElementById(`thumb-${p.id}`);
          if (thumb) thumb.src = p.avatar_url;
        }

        if (p.id !== "user") {
          avatarStage.updateIdleVideo(p.id, p.idle_video_url || "");
          // Viseme-beelden hebben voorrang: dan geen idle/talk-loops over het gezicht.
          if (p.viseme_url) {
            avatarStage.updateVisemes(p.id, p.viseme_url);
            avatarStage.updateIdleVideo(p.id, "");
            avatarStage.updateTalkVideo(p.id, "");
          } else {
            avatarStage.updateVisemes(p.id, ""); // ander scenario zonder beeldenset: gewoon het portret
            avatarStage.updateTalkVideo(p.id, p.talk_video_url || "");
          }
        }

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
  // Chat Zijbalk & Transcript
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
        : (entry.speaker_name || entry.speaker || "AI").slice(0, 1).toUpperCase();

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
  // Instellingen Modal + Portret-uploads + Auto-Detectie
  // =========================================================================
  async function fetchProviderDetection() {
    try {
      const resp = await fetch("/api/providers/status");
      if (!resp.ok) return;
      renderDetectionBar(await resp.json());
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

  document.querySelectorAll(".avatar-file-input").forEach((input) => {
    input.addEventListener("change", async () => {
      const file = input.files && input.files[0];
      const agentId = input.dataset.agent;
      if (!file || !agentId) return;

      const formData = new FormData();
      formData.append("file", file);

      try {
        const resp = await fetch(`/api/avatars/upload/${agentId}`, {
          method: "POST",
          body: formData,
        });
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        const data = await resp.json();
        if (data.avatar && data.avatar.url) {
          avatarStage.updatePortrait(agentId, data.avatar.url);
          const thumb = document.getElementById(`thumb-${agentId}`);
          if (thumb) thumb.src = data.avatar.url;
        }
        showToast(`Portret voor ${agentId} bijgewerkt!`);
      } catch (err) {
        showToast(`Upload mislukt: ${err.message}`, "error");
      } finally {
        input.value = "";
      }
    });
  });

  // Stemkiezer (Gemini Live / TTS): prebuilt stem + vrije regie per panellid, met stemproef.
  function renderLiveVoicePickers(s) {
    const catalog = s.gemini_voice_catalog || {};
    const chosen = s.gemini_voices || {};
    document.querySelectorAll(".live-voice-select").forEach((sel) => {
      const agent = sel.dataset.agent;
      const current = (chosen[agent] && chosen[agent].voice) || "";
      const groups = agent === "claude" ? ["female", "male"] : ["male", "female"];
      sel.innerHTML = "";
      groups.forEach((g) => {
        const og = document.createElement("optgroup");
        og.label = g === "male" ? "Mannelijk" : "Vrouwelijk";
        (catalog[g] || []).forEach((v) => {
          const opt = document.createElement("option");
          opt.value = v.id;
          opt.textContent = v.label;
          og.appendChild(opt);
        });
        sel.appendChild(og);
      });
      if (current) sel.value = current;
      const styleEl = document.getElementById(`liveStyle-${agent}`);
      if (styleEl) styleEl.value = (chosen[agent] && chosen[agent].style) || "";
    });
  }

  function syncVoicePickerVisibility() {
    const engine = selectVoiceEngine ? selectVoiceEngine.value : "live";
    document.querySelectorAll(".voice-pick-row").forEach((el) => el.classList.toggle("hidden", engine === "kokoro" || engine === "edge"));
    document.querySelectorAll(".kokoro-pick-row").forEach((el) => el.classList.toggle("hidden", engine !== "kokoro"));
  }
  if (selectVoiceEngine) selectVoiceEngine.addEventListener("change", syncVoicePickerVisibility);

  function renderKokoroPickers(s) {
    const catalog = s.kokoro_voice_catalog || {};
    const chosen = s.kokoro_voices || {};
    document.querySelectorAll(".kokoro-voice-select").forEach((sel) => {
      const agent = sel.dataset.agent;
      const groups = agent === "claude" ? ["female", "male"] : ["male", "female"];
      sel.innerHTML = "";
      groups.forEach((g) => {
        const og = document.createElement("optgroup");
        og.label = g === "male" ? "Mannelijk (US)" : "Vrouwelijk (US)";
        (catalog[g] || []).forEach((id) => {
          const opt = document.createElement("option");
          opt.value = id;
          opt.textContent = id;
          og.appendChild(opt);
        });
        sel.appendChild(og);
      });
      if (chosen[agent] && chosen[agent].voice) sel.value = chosen[agent].voice;
      const speedEl = document.getElementById(`kokoroSpeed-${agent}`);
      if (speedEl) speedEl.value = chosen[agent] && chosen[agent].speed ? String(chosen[agent].speed) : "1";
    });
  }

  function collectKokoroVoices() {
    const out = {};
    document.querySelectorAll(".kokoro-voice-select").forEach((sel) => {
      const agent = sel.dataset.agent;
      const speedEl = document.getElementById(`kokoroSpeed-${agent}`);
      out[agent] = { voice: sel.value, speed: speedEl ? Number(speedEl.value) || 1 : 1 };
    });
    return out;
  }

  function collectLiveVoices() {
    const out = {};
    document.querySelectorAll(".live-voice-select").forEach((sel) => {
      const agent = sel.dataset.agent;
      const styleEl = document.getElementById(`liveStyle-${agent}`);
      out[agent] = { voice: sel.value, style: styleEl ? styleEl.value.trim() : "" };
    });
    return out;
  }

  let previewAudio = null;
  document.querySelectorAll(".btn-voice-preview").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const agent = btn.dataset.agent;
      const engine = btn.dataset.engine || "live";
      const choice = (engine === "kokoro" ? collectKokoroVoices() : collectLiveVoices())[agent] || {};
      const original = btn.textContent;
      btn.disabled = true;
      btn.textContent = "Bezig...";
      try {
        const resp = await fetch("/api/voice_preview", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            agent,
            engine,
            voice: choice.voice,
            style: choice.style || null,
            speed: choice.speed || null,
          }),
        });
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        const blob = await resp.blob();
        if (previewAudio) previewAudio.pause();
        previewAudio = new Audio(URL.createObjectURL(blob));
        await previewAudio.play();
      } catch (err) {
        showToast(`Stemproef mislukt: ${err.message}`, "error");
      } finally {
        btn.disabled = false;
        btn.textContent = original;
      }
    });
  });

  // De keuzelijst combineert modus + API-vendor ("api_gemini" / "api_claude").
  function toModeOption(cfg) {
    const mode = cfg.mode || "mock";
    if (mode !== "api") return mode;
    return cfg.api_vendor === "claude" || cfg.api_vendor === "openai" ? "api_claude" : "api_gemini";
  }

  function fromModeOption(value) {
    if (value === "api_gemini") return { mode: "api", api_vendor: "gemini" };
    if (value === "api_claude") return { mode: "api", api_vendor: "claude" };
    return { mode: value, api_vendor: undefined };
  }

  function updateProviderFieldVisibility(agentId, mode) {
    const baseUrlWrap = document.querySelector(`.field-baseurl-${agentId}`);
    const keyWrap = document.querySelector(`.field-key-${agentId}`);
    if (baseUrlWrap) baseUrlWrap.classList.toggle("hidden", mode !== "openai_compatible");
    if (keyWrap) keyWrap.classList.toggle("hidden", mode === "mock" || mode === "cli");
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

    if (modalScenarioSelect) {
      modalScenarioSelect.value = s.scenario || state.scenario || "standard";
    }
    inputAvatarWorkerUrl.value = s.avatar_worker_url || "";
    if (selectVoiceEngine) selectVoiceEngine.value = s.voice_engine || "live";
    if (selectAvatarEngine) selectAvatarEngine.value = s.avatar_engine || "live";
    const bargeToggle = document.getElementById("toggleVoiceBargeIn");
    if (bargeToggle) bargeToggle.checked = state.voiceBargeIn;
    renderLiveVoicePickers(s);
    renderKokoroPickers(s);
    syncVoicePickerVisibility();

    const g = providers.gemini || {};
    geminiMode.value = toModeOption(g);
    geminiModel.value = g.model || "gemini-3.5-flash-lite";
    geminiBaseUrl.value = g.base_url || "http://localhost:11434/v1";
    chipGeminiStatus.textContent = (MODE_LABELS[g.mode] || "Simulatie") + (g.has_api_key ? " · key ok" : "");
    chipGeminiStatus.classList.toggle("live", g.mode && g.mode !== "mock");
    updateProviderFieldVisibility("gemini", fromModeOption(geminiMode.value).mode);

    const c = providers.claude || {};
    claudeMode.value = toModeOption(c);
    claudeModel.value = c.model || "gemini-3.5-flash-lite";
    claudeBaseUrl.value = c.base_url || "http://localhost:11434/v1";
    chipClaudeStatus.textContent = (MODE_LABELS[c.mode] || "Simulatie") + (c.has_api_key ? " · key ok" : "");
    chipClaudeStatus.classList.toggle("live", c.mode && c.mode !== "mock");
    updateProviderFieldVisibility("claude", fromModeOption(claudeMode.value).mode);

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
    sel.addEventListener("change", () =>
      updateProviderFieldVisibility(sel.dataset.agent, fromModeOption(sel.value).mode)
    );
  });

  selectTtsLanguage.addEventListener("change", () => renderNeuralVoiceSelects(selectTtsLanguage.value));

  inputSpeechRate.addEventListener("input", () => {
    const val = Number(inputSpeechRate.value) || 1.05;
    speechRateValue.textContent = `${val.toFixed(2)}x (${formatRateToEdgePercent(val)})`;
  });

  btnTestColab.addEventListener("click", async () => {
    const url = inputAvatarWorkerUrl.value.trim();
    colabTestResult.textContent = "Verbinding met Colab MuseTalk worker testen...";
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
      colabTestResult.textContent = "Kon lokale backend niet bereiken voor de test.";
    }
  });

  settingsForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const bargeToggle = document.getElementById("toggleVoiceBargeIn");
    if (bargeToggle) {
      state.voiceBargeIn = bargeToggle.checked;
      localStorage.setItem("roundtable.voiceBargeIn", state.voiceBargeIn ? "1" : "0");
    }
    const rateVal = Number(inputSpeechRate.value) || 1.05;
    const payload = {
      avatar_worker_url: inputAvatarWorkerUrl.value.trim(),
      voice_engine: selectVoiceEngine ? selectVoiceEngine.value : undefined,
      avatar_engine: selectAvatarEngine ? selectAvatarEngine.value : undefined,
      gemini_voices: collectLiveVoices(),
      kokoro_voices: collectKokoroVoices(),
      scenario: modalScenarioSelect ? modalScenarioSelect.value : state.scenario,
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
          ...fromModeOption(geminiMode.value),
          model: geminiModel.value.trim(),
          base_url: geminiBaseUrl.value.trim(),
          api_key: geminiApiKey.value.trim() || undefined,
        },
        claude: {
          ...fromModeOption(claudeMode.value),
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
      showToast("Instellingen lokaal opgeslagen.", "info");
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
      stopAllMedia();
      state.isBusy = false;
      setAllTilesIdle();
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
        if (data.active_speaker && data.active_phase) {
          setTilePhase(data.active_speaker, data.active_phase);
        } else {
          setAllTilesIdle();
        }
        syncControls();
        break;

      case "audio_chunk":
        handleAudioChunk(data);
        break;

      case "director_state":
        renderDirectorState(data);
        break;

      case "audio_end":
        handleAudioEnd(data);
        break;

      case "caption":
        if (data.speaker && !state.finishedTurnIds.has(data.turn_id)) {
          updateTileCaption(data.speaker, data.text);
        }
        break;

      case "message":
        if (data.entry && data.streamed) {
          appendMessage(data.entry);
          if (!data.await_speech && data.entry.speaker !== "user") {
            updateTileCaption(data.entry.speaker, data.entry.text);
          }
        } else if (data.entry) {
          appendMessage(data.entry);
          if (data.entry.speaker !== "user") {
            handleAgentMediaTurn(
              data.entry,
              data.turn_id,
              Boolean(data.await_speech),
              data.avatar_media || null,
              data.audio_url || null
            );
          } else {
            updateTileCaption("user", data.entry.text);
          }
        }
        break;

      case "speaker_state": {
        const wasBusy = state.isBusy;
        state.isBusy = Boolean(data.is_busy);
        if (data.turn_id) state.pendingTurnId = data.turn_id;
        if (data.speaker) {
          // Backend stuurt uitsluitend `thinking` of `preparing`; `speaking` start pas bij `<audio>`/`<video>` `playing`!
          setTilePhase(data.speaker, data.phase || "preparing", data.speaker_name || null);
        } else {
          setAllTilesIdle();
        }
        syncControls();

        // Auto-Flow: heractiveer microfoon zodra de laatste agent klaar is met spreken
        if (wasBusy && !state.isBusy && state.micModeActive) {
          state.sttPausedForAgents = false;
          setTimeout(() => {
            if (state.micModeActive && !state.isBusy) {
              startRecognitionInstance();
            }
          }, 360);
        }
        break;
      }

      case "speaker_pulse":
        if (data.speaker === "user") {
          pulseUserSpeaking(data.duration_ms || 950);
        }
        break;

      case "stop_speech":
        stopAllMedia();
        break;

      case "interrupted":
        stopAllMedia();
        state.isBusy = false;
        setAllTilesIdle();
        syncControls();
        if (state.micModeActive) {
          state.sttPausedForAgents = false;
          setTimeout(() => startRecognitionInstance(), 220);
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

  // =========================================================================
  // Gebruikersacties
  // =========================================================================
  function autoResizeInput() {
    messageInput.style.height = "auto";
    messageInput.style.height = `${Math.min(messageInput.scrollHeight, 120)}px`;
  }

  function submitUserMessage(textOverride = null, forceAutoRound = null) {
    ensureAudioGraph();
    const text = (textOverride !== null ? textOverride : messageInput.value).trim();
    if (director.active && !text) {
      directorAdvance();
      return;
    }
    if (!text) return;

    if (director.active) {
      // Director Mode: jouw (live gesproken) regel komt in de chat, de reactie is vooraf gerenderd.
      sendPayload({ action: "user_message", text, auto_round: false });
      messageInput.value = "";
      autoResizeInput();
      directorAdvance(text);
      return;
    }

    const shouldAutoRound = forceAutoRound !== null ? forceAutoRound : state.autoFlow;
    if (shouldAutoRound && (state.isBusy || state.currentSpeechTurnId)) {
      stopAllMedia();
    }

    const sent = sendPayload({
      action: "user_message",
      text,
      auto_round: shouldAutoRound,
      wait_for_speech: true,
    });
    if (sent) {
      messageInput.value = "";
      autoResizeInput();
      if (!state.micModeActive) messageInput.focus();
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
      ensureAudioGraph();
      const target = btn.dataset.target;
      if (!target || state.isBusy) return;

      const pendingText = messageInput.value.trim();
      if (pendingText) {
        submitUserMessage(pendingText, false);
      }

      sendPayload({ action: "request_turn", target, wait_for_speech: true });
    });
  });

  const btnLayout = document.getElementById("btnLayout");
  if (btnLayout) {
    btnLayout.addEventListener("click", () => applyLayout(currentLayout() === "tiktok" ? "desktop" : "tiktok"));
  }
  applyLayout(currentLayout());

  if (scenarioSelect) {
    scenarioSelect.addEventListener("change", () => {
      const next = scenarioSelect.value;
      applyScenarioUI(next);
      sendPayload({ action: "set_scenario", scenario: next });
      // Blur select zodat Spatiebalk direct weer werkt voor Barge-in
      scenarioSelect.blur();
    });
  }

  document.querySelectorAll(".starter-chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      const prompt = chip.dataset.prompt;
      if (prompt) submitUserMessage(prompt);
    });
  });

  btnMic.addEventListener("click", toggleMicrophone);

  btnTtsMute.addEventListener("click", () => {
    state.ttsMuted = !state.ttsMuted;
    btnTtsMute.classList.toggle("is-on", !state.ttsMuted);
    btnTtsMute.classList.toggle("is-muted", state.ttsMuted);
    btnTtsMute.querySelector(".tts-on-icon").classList.toggle("hidden", state.ttsMuted);
    btnTtsMute.querySelector(".tts-off-icon").classList.toggle("hidden", !state.ttsMuted);

    if (ttsAudioPlayer) ttsAudioPlayer.muted = state.ttsMuted;
    if (state.streamGain) state.streamGain.gain.value = state.ttsMuted ? 0 : 1;
    ["gemini", "claude", "custom"].forEach((id) => {
      const v = avatarStage.getVideoElement(id);
      if (v) v.muted = state.ttsMuted;
    });

    if (state.ttsMuted && state.currentSpeechTurnId) {
      const activeTurn = state.currentSpeechTurnId;
      stopAllMedia();
      state.currentSpeechTurnId = activeTurn;
      confirmSpeechDone(activeTurn, "user_muted");
    }
    showToast(state.ttsMuted ? "Spraakuitvoer gedempt." : "Spraakuitvoer ingeschakeld.");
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
    stopAllMedia();
    if (state.micModeActive) {
      state.micModeActive = false;
      state.sttPausedForAgents = false;
      btnMic.classList.remove("is-recording");
      stopRecognitionInstance();
      stopMicLevelMeter();
    }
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

  // =========================================================================
  // Director Mode: vooraf gerenderde clips, instant afgespeeld op jouw cue
  // =========================================================================
  const directorModal = document.getElementById("directorModal");
  const directorScriptEl = document.getElementById("directorScript");
  const directorVoiceEl = document.getElementById("directorVoice");
  const directorLinesEl = document.getElementById("directorLines");
  const directorMessageEl = document.getElementById("directorMessage");
  const directorPrompter = document.getElementById("directorPrompter");
  const directorPrompterText = document.getElementById("directorPrompterText");

  const director = {
    state: null,
    active: false,
    pointer: 0,
    blobs: {},
    playing: false,
    currentSpeaker: null,
  };

  function speakerLabel(id) {
    if (id === "user") return "Jij";
    const p = state.participantsById[id];
    return p ? p.name : id;
  }

  function renderDirectorState(data) {
    director.state = data;
    const script = data.script;
    if (directorScriptEl && !directorScriptEl.value.trim()) {
      directorScriptEl.value = (script && script.raw) || data.default_script || "";
    }
    if (data.message) directorMessageEl.textContent = data.message;
    else if (data.rendering) directorMessageEl.textContent = "Bezig met renderen...";
    directorLinesEl.innerHTML = "";
    if (!script) return;
    script.lines.forEach((line) => {
      const li = document.createElement("li");
      li.dataset.status = line.speaker === "user" ? "user" : line.status;
      const meta =
        line.speaker === "user"
          ? "jij, live"
          : `${line.status}${line.kind ? " · " + (line.kind === "lipsync" ? "echte lip-sync" : "praat-loop") : ""}${
              line.duration ? " · " + line.duration.toFixed(1) + "s" : ""
            }${line.error ? " · " + line.error : ""}`;
      li.innerHTML = `<strong></strong> <span class="dl-text"></span><span class="dl-meta"></span>`;
      li.querySelector("strong").textContent = speakerLabel(line.speaker) + ":";
      li.querySelector(".dl-text").textContent = line.text;
      li.querySelector(".dl-meta").textContent = `(${meta})`;
      directorLinesEl.appendChild(li);
    });
  }

  async function openDirector() {
    directorModal.classList.remove("hidden");
    try {
      const resp = await fetch("/api/director");
      renderDirectorState(await resp.json());
    } catch {
      directorMessageEl.textContent = "Kon Director-status niet laden.";
    }
  }

  document.getElementById("btnDirector").addEventListener("click", openDirector);
  document.getElementById("btnCloseDirector").addEventListener("click", () => directorModal.classList.add("hidden"));

  document.getElementById("btnDirectorRender").addEventListener("click", async () => {
    directorMessageEl.textContent = "Renderen gestart...";
    try {
      const resp = await fetch("/api/director/render", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ script: directorScriptEl.value, voice: directorVoiceEl.value }),
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
      renderDirectorState(data);
    } catch (err) {
      directorMessageEl.textContent = `Renderen mislukt: ${err.message}`;
    }
  });

  document.getElementById("btnDirectorStart").addEventListener("click", startDirector);

  async function startDirector() {
    const script = director.state && director.state.script;
    if (!script || !script.lines.some((l) => l.speaker !== "user" && l.status === "ready")) {
      showToast("Render eerst de clips.", "warning");
      return;
    }
    directorMessageEl.textContent = "Clips voorladen...";
    Object.values(director.blobs).forEach((u) => URL.revokeObjectURL(u));
    director.blobs = {};
    await Promise.all(
      script.lines
        .filter((l) => l.speaker !== "user" && l.status === "ready" && l.url)
        .map(async (l) => {
          const resp = await fetch(`${l.url}?v=${script.rendered_at || 0}`);
          director.blobs[l.index] = URL.createObjectURL(await resp.blob());
        })
    );
    stopAllMedia();
    director.active = true;
    director.pointer = 0;
    director.playing = false;
    directorModal.classList.add("hidden");
    directorPrompter.classList.remove("hidden");
    ensureAudioGraph();
    updatePrompter();
    showToast("Director Mode actief: zeg je regel, de reactie start direct.", "info");
  }

  function stopDirector() {
    if (!director.active) return;
    stopDirectorClip();
    director.active = false;
    directorPrompter.classList.add("hidden");
    showToast("Director Mode gestopt.", "info");
  }

  function updatePrompter() {
    const lines = (director.state && director.state.script && director.state.script.lines) || [];
    const next = lines[director.pointer];
    if (!next) {
      directorPrompterText.textContent = "Einde van het script. Esc = stoppen.";
    } else if (next.speaker === "user") {
      directorPrompterText.textContent = `Jouw regel: "${next.text}"`;
    } else {
      directorPrompterText.textContent = `Volgende: ${speakerLabel(next.speaker)} (Enter / →)`;
    }
  }

  // Eén MediaElementSource per <video> (mag maar één keer aangemaakt worden).
  const mediaAnalysers = new WeakMap();
  function mediaAnalyserFor(el) {
    if (mediaAnalysers.has(el)) {
      const entry = mediaAnalysers.get(el);
      entry.gain.gain.value = state.ttsMuted ? 0 : 1;
      return entry.analyser;
    }
    const ctx = ensureAudioGraph();
    if (!ctx) return null;
    try {
      const source = ctx.createMediaElementSource(el);
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 256;
      analyser.smoothingTimeConstant = 0.5;
      const gain = ctx.createGain();
      gain.gain.value = state.ttsMuted ? 0 : 1;
      source.connect(analyser);
      analyser.connect(gain);
      gain.connect(ctx.destination);
      mediaAnalysers.set(el, { analyser, gain });
      return analyser;
    } catch {
      return null;
    }
  }

  function stopDirectorClip() {
    if (director.currentSpeaker) {
      avatarStage.setPlaying(director.currentSpeaker, false);
      stopVisualizerLoop();
      state.currentSpeechTurnId = null;
      const v = avatarStage.getVideoElement(director.currentSpeaker);
      if (v) {
        v.onended = null;
        v.onplaying = null;
      }
      avatarStage.stopVideo(director.currentSpeaker);
      setTilePhase(director.currentSpeaker, "idle");
    }
    director.currentSpeaker = null;
    director.playing = false;
  }

  function directorAdvance(spokenText = null) {
    if (!director.active || director.playing) return;
    const lines = director.state.script.lines;
    // Sla jouw eigen regel(s) over (die zeg je live) en speel het volgende AI-blok.
    let addedUser = false;
    while (lines[director.pointer] && lines[director.pointer].speaker === "user") {
      if (!spokenText && !addedUser) {
        sendPayload({ action: "user_message", text: lines[director.pointer].text, auto_round: false });
        addedUser = true;
      }
      director.pointer += 1;
    }
    playDirectorLine();
  }

  function playDirectorLine() {
    const lines = director.state.script.lines;
    const line = lines[director.pointer];
    if (!line || line.speaker === "user") {
      director.playing = false;
      updatePrompter();
      // Microfoon weer aanzetten voor jouw volgende regel.
      if (state.micModeActive) {
        state.sttPausedForAgents = false;
        setTimeout(() => startRecognitionInstance(), 200);
      }
      return;
    }
    const src = director.blobs[line.index];
    director.pointer += 1;
    if (!src) {
      playDirectorLine();
      return;
    }
    const videoEl = avatarStage.getVideoElement(line.speaker);
    if (!videoEl) return;
    director.playing = true;
    director.currentSpeaker = line.speaker;
    // Echte lip-sync-clip (Colab): video tonen. Anders: alleen de stem afspelen en het gezicht
    // met de viseme-beelden laten meebewegen op die stem.
    const useVisemes = line.kind !== "lipsync" && avatarStage.hasVisemes(line.speaker);
    const clipTurnId = `director-${line.index}-${Date.now()}`;
    const analyser = useVisemes ? mediaAnalyserFor(videoEl) : null;
    videoEl.muted = useVisemes ? false : state.ttsMuted;
    videoEl.src = src;
    videoEl.onplaying = () => {
      if (useVisemes && analyser) {
        state.currentSpeechTurnId = clipTurnId;
        state.currentSpeakingAgent = line.speaker;
        startAnalyserVisualizer(line.speaker, clipTurnId, false, analyser);
      } else {
        avatarStage.setVideoMode(line.speaker, true);
      }
      setTilePhase(line.speaker, "speaking", speakerLabel(line.speaker));
      updateTileCaption(line.speaker, line.text);
    };
    videoEl.onended = () => {
      if (state.currentSpeechTurnId === clipTurnId) {
        state.currentSpeechTurnId = null;
        state.currentSpeakingAgent = null;
        stopVisualizerLoop();
      }
      avatarStage.setPlaying(line.speaker, false);
      avatarStage.stopVideo(line.speaker);
      setTilePhase(line.speaker, "idle");
      director.currentSpeaker = null;
      playDirectorLine();
    };
    videoEl.play().catch(() => {
      director.playing = false;
      showToast("Browser blokkeerde afspelen: klik één keer op de pagina.", "warning");
    });
    const now = new Date();
    appendMessage({
      id: `director-${line.index}-${Date.now()}`,
      speaker: line.speaker,
      speaker_name: speakerLabel(line.speaker),
      text: line.text,
      mode: "director",
      time_display: `${String(now.getHours()).padStart(2, "0")}:${String(now.getMinutes()).padStart(2, "0")}`,
    });
    updatePrompter();
  }

  document.addEventListener("keydown", (event) => {
    if (!director.active) return;
    const target = event.target;
    const isTyping = target && (target.tagName === "INPUT" || target.tagName === "TEXTAREA" || target.isContentEditable);
    if (event.key === "Escape") {
      event.preventDefault();
      stopDirector();
    } else if (!isTyping && (event.key === "Enter" || event.key === "ArrowRight")) {
      event.preventDefault();
      directorAdvance();
    } else if (!isTyping && event.code === "Space" && director.playing) {
      event.preventDefault();
      event.stopImmediatePropagation();
      stopDirectorClip();
      updatePrompter();
    }
  }, true);

  // =========================================================================
  // Spelvoortgang (in-game helpdesk concept)
  // =========================================================================
  const progressModal = document.getElementById("progressModal");
  const progressEnabled = document.getElementById("progressEnabled");

  async function openProgress() {
    progressModal.classList.remove("hidden");
    try {
      const data = await (await fetch("/api/progress")).json();
      progressEnabled.checked = Boolean(data.enabled);
      document.querySelectorAll(".progress-input").forEach((el) => {
        el.value = data[el.dataset.key] || "";
      });
    } catch {
      showToast("Kon spelvoortgang niet laden.", "error");
    }
  }

  async function saveProgress() {
    const payload = { enabled: progressEnabled.checked };
    document.querySelectorAll(".progress-input").forEach((el) => {
      payload[el.dataset.key] = el.value;
    });
    const resp = await fetch("/api/progress", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
  }

  document.getElementById("btnProgress").addEventListener("click", openProgress);
  document.getElementById("btnCloseProgress").addEventListener("click", () => progressModal.classList.add("hidden"));
  document.getElementById("btnProgressSave").addEventListener("click", async () => {
    try {
      await saveProgress();
      progressModal.classList.add("hidden");
      showToast("Spelvoortgang opgeslagen: Jason & Lucia weten waar je zit.", "info");
    } catch (err) {
      showToast(`Opslaan mislukt: ${err.message}`, "error");
    }
  });
  document.getElementById("btnProgressAsk").addEventListener("click", async () => {
    try {
      await saveProgress();
    } catch {
      // vraag toch stellen
    }
    progressModal.classList.add("hidden");
    submitUserMessage("Jason, Lucia, I'm stuck. Based on where I'm at in the game, what should I do next?", true);
  });

  // Start applicatie
  initPreferences();
  startTimer();
  startWebcam();
  connectWebSocket();
  fetchProviderDetection();
})();
