(() => {
  "use strict";

  const THEME_KEY = "roundtable_theme";
  const AUTOFLOW_KEY = "roundtable_autoflow";
  const STT_SILENCE_MS = 1800;

  const MODE_LABELS = {
    mock: "Simulatie",
    cli: "CLI",
    api: "API",
    openai_compatible: "Custom / Ollama",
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
    gta_vi: {
      badge: "GTA VI · Vice City Live Call",
      title: "Talk live with Jason & Lucia",
      desc: 'Hit <strong>Enter</strong> or turn on your <strong>Mic</strong> (English) to jump right in. Say <em>"Lucia, ..."</em> or <em>"Jason, ..."</em> to give them the floor first. Press <strong>Spacebar</strong> anytime to interrupt.',
      chips: [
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
        ? "Auto-Flow AAN: Enter of 1,8s spraakstilte start automatisch de ronde."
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

  function startAnalyserVisualizer(speakerId, turnId, synthetic = false) {
    stopVisualizerLoop();
    const analyser = !synthetic ? state.analyserNode : null;
    const buf = analyser ? new Uint8Array(analyser.fftSize) : null;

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
      } else {
        const t = now * 0.001;
        level = 0.25 + 0.55 * Math.abs(Math.sin(t * 9.5) * Math.cos(t * 4.3));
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
    const isGta = state.scenario === "gta_vi";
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
    if (!spoken) return;

    if (state.autoFlow) {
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

    if (state.isRecognizing || !state.micModeActive || state.isBusy) return;

    const recognition = new SpeechRecognition();
    const recLang = state.scenario === "gta_vi" || state.ttsLanguage === "en" ? "en-US" : "nl-NL";
    recognition.lang = recLang;
    recognition.interimResults = true;
    recognition.continuous = true;
    recognition.maxAlternatives = 1;
    state.recognition = recognition;
    state.sttAccumulatedText = "";
    state.sttLastText = "";

    recognition.onstart = () => {
      state.isRecognizing = true;
      sttBanner.classList.remove("is-error");
      sttBannerText.textContent = state.autoFlow
        ? `Microfoon actief (${recLang}) — spreek vrijuit (1,8s stilte = automatisch versturen)...`
        : `Microfoon actief (${recLang}) — spreek je bericht in...`;
      sttBanner.classList.remove("hidden");
      setTilePhase("user", "speaking", "Jij");
    };

    recognition.onresult = (event) => {
      let combined = "";
      for (let i = 0; i < event.results.length; i++) {
        const alt = event.results[i][0];
        if (alt && alt.transcript) {
          combined += `${alt.transcript} `;
        }
      }
      const cleaned = combined.replace(/\s+/g, " ").trim();
      if (!cleaned) return;

      sttBanner.classList.remove("is-error");
      state.sttAccumulatedText = cleaned;
      sttBannerText.textContent = `"${cleaned}"`;
      messageInput.value = cleaned;
      autoResizeInput();

      // Reset de 1,8s stilte-timer betrouwbaar bij elke herkende verandering
      if (cleaned !== state.sttLastText) {
        state.sttLastText = cleaned;
        clearSttSilenceTimer();
        if (state.autoFlow) {
          state.sttSilenceTimer = setTimeout(() => {
            flushSpokenTranscript();
          }, STT_SILENCE_MS);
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

      if (state.micModeActive && !state.isBusy && !state.sttPausedForAgents) {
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
    stopAllMedia();
    state.isBusy = false;
    setAllTilesIdle();
    syncControls();
    sendPayload({ action: "interrupt" });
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
      if (statusText) statusText.textContent = id === "user" ? "Gereed" : "Luistert";
    });
    Object.values(tileCaptions).forEach((el) => el && el.classList.add("hidden"));
    activeBanner.classList.add("hidden");
  }

  function setTilePhase(speakerId, phase, speakerName = null) {
    if (!speakerId || phase === "idle") {
      if (speakerId && participantCards[speakerId]) {
        const card = participantCards[speakerId];
        card.classList.remove("is-speaking", "is-thinking", "is-preparing");
        const st = card.querySelector(".status-text");
        if (st) st.textContent = speakerId === "user" ? "Gereed" : "Luistert";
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
          statusText.textContent = id === "user" ? "Gereed" : "Luistert";
        } else if (phase === "thinking") {
          statusText.textContent = "Denkt na...";
        } else if (phase === "preparing") {
          statusText.textContent = "Bereidt voor...";
        } else {
          statusText.textContent = "Aan het woord";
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
    const resolved = scenario === "gta_vi" ? "gta_vi" : "standard";
    state.scenario = resolved;
    const isGta = resolved === "gta_vi";

    if (scenarioSelect) {
      scenarioSelect.value = resolved;
      scenarioSelect.classList.toggle("is-gta", isGta);
    }
    if (modalScenarioSelect) {
      modalScenarioSelect.value = resolved;
    }
    if (rulesPillLabel) {
      rulesPillLabel.textContent = isGta ? "Vice City RP" : "Caveman-regels";
    }
    if (btnTurnGeminiLabel) btnTurnGeminiLabel.textContent = isGta ? "Jason" : "Gemini";
    if (btnTurnClaudeLabel) btnTurnClaudeLabel.textContent = isGta ? "Lucia" : "Claude";
    renderStarterPrompts(resolved);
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
    } else {
      panelModeBadge.textContent = "Live modus";
      panelModeBadge.classList.add("live");
    }

    const isColab = data.avatar_mode === "colab";
    avatarModeBadge.textContent = isColab ? "Piste 1 · Wav2Lip GPU" : "Piste 2 · Lokaal";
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

        const aiBadge = document.getElementById(`ai-badge-${p.id}`);
        if (aiBadge) {
          aiBadge.textContent =
            p.badge || `AI · ${(p.name || p.id).split("/")[0].trim()}`;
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

    const g = providers.gemini || {};
    geminiMode.value = g.mode || "mock";
    geminiModel.value = g.model || "gemini-2.5-flash";
    geminiBaseUrl.value = g.base_url || "http://localhost:11434/v1";
    chipGeminiStatus.textContent = (MODE_LABELS[g.mode] || "Simulatie") + (g.has_api_key ? " · key ok" : "");
    chipGeminiStatus.classList.toggle("live", g.mode && g.mode !== "mock");
    updateProviderFieldVisibility("gemini", geminiMode.value);

    const c = providers.claude || {};
    claudeMode.value = c.mode || "mock";
    claudeModel.value = c.model || "claude-sonnet-4-20250514";
    claudeBaseUrl.value = c.base_url || "http://localhost:11434/v1";
    chipClaudeStatus.textContent = (MODE_LABELS[c.mode] || "Simulatie") + (c.has_api_key ? " · key ok" : "");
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
    sel.addEventListener("change", () => updateProviderFieldVisibility(sel.dataset.agent, sel.value));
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
    const rateVal = Number(inputSpeechRate.value) || 1.05;
    const payload = {
      avatar_worker_url: inputAvatarWorkerUrl.value.trim(),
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

      case "message":
        if (data.entry) {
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
    if (!text) return;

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

  // Start applicatie
  initPreferences();
  startTimer();
  startWebcam();
  connectWebSocket();
  fetchProviderDetection();
})();
