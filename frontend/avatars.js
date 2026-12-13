/**
 * Roundtable v5 — Avatar-controller.
 *
 * - Live (standaard): per panellid een optionele `<id>_idle.mp4` (ademen/knipperen) en
 *   `<id>_talk.mp4` (praten) uit `frontend/assets/avatars/`. Tijdens het afspelen van de stem
 *   schakelt de tegel op het ritme van de echte audio (AnalyserNode) tussen idle en talk, met
 *   een korte crossfade. Zonder loops: het portret beweegt subtiel mee op de stem.
 *
 * - Piste 2 (Lokaal): toont het fotorealistische portret uit `frontend/assets/avatars/`
 *   en tekent UITSLUITEND tijdens actief afspelen (`playing`) een strakke Teams
 *   audio-visualizer op het transparante overlay-canvas, aangedreven door Web Audio `AnalyserNode`.
 * - Piste 1 (Colab GPU / MuseTalk): speelt de gerenderde MP4-clip met ingebouwde audio
 *   vloeiend af in het `<video>`-element van de tegel en schakelt na afloop terug naar het portret.
 */

(() => {
  "use strict";

  const ACCENTS = {
    user: "#818cf8",
    gemini: "#38bdf8",
    claude: "#fb923c",
    custom: "#10b981",
  };

  class TileVisualizer {
    constructor(speakerId) {
      this.speakerId = speakerId;
      this.accent = ACCENTS[speakerId] || ACCENTS.custom;
      this.canvas = document.getElementById(`viz-${speakerId}`);
      this.ctx = this.canvas ? this.canvas.getContext("2d") : null;
      this.portraitEl = document.getElementById(`portrait-${speakerId}`);
      this.idleVideoEl = document.getElementById(`idle-${speakerId}`);
      this.videoEl = document.getElementById(`video-${speakerId}`);
      this.talkVideoEl = document.getElementById(`talk-${speakerId}`);
      this.currentTalkUrl = "";
      this.talkVisible = false;
      this.lastVoiceAt = 0;
      this.streamBadgeEl = document.getElementById(`stream-badge-${speakerId}`);
      this.currentIdleUrl = "";

      this.isPlaying = false;
      this.audioLevel = 0;
      this.smoothedLevel = 0;
      this.videoActive = false;
      this.phaseOffset = Math.random() * Math.PI * 2;
    }

    setPortraitUrl(url) {
      if (this.portraitEl && url) {
        this.portraitEl.src = url;
      }
    }

    setIdleVideoUrl(url) {
      if (!this.idleVideoEl) return;
      if (!url) {
        this.currentIdleUrl = "";
        this.idleVideoEl.pause();
        this.idleVideoEl.removeAttribute("src");
        this.idleVideoEl.classList.add("hidden");
        return;
      }
      if (this.currentIdleUrl === url) return;
      this.currentIdleUrl = url;
      this.idleVideoEl.src = url;
      this.idleVideoEl.muted = true;
      this.idleVideoEl.loop = true;
      this.idleVideoEl.onplaying = () => {
        this.idleVideoEl.classList.remove("hidden");
      };
      this.idleVideoEl.onerror = () => {
        this.idleVideoEl.classList.add("hidden");
      };
      this.idleVideoEl.play().catch(() => {});
    }

    setTalkVideoUrl(url) {
      if (!this.talkVideoEl) return;
      if (!url) {
        this.currentTalkUrl = "";
        this.setTalkVisible(false);
        this.talkVideoEl.removeAttribute("src");
        return;
      }
      if (this.currentTalkUrl === url) return;
      this.currentTalkUrl = url;
      this.talkVideoEl.src = url;
      this.talkVideoEl.muted = true;
      this.talkVideoEl.loop = true;
      this.talkVideoEl.load();
    }

    setTalkVisible(visible) {
      if (!this.talkVideoEl || this.talkVisible === visible) return;
      this.talkVisible = visible;
      this.talkVideoEl.classList.toggle("is-visible", visible);
      if (visible) {
        this.talkVideoEl.play().catch(() => {});
      }
    }

    setPlaying(active) {
      this.isPlaying = Boolean(active);
      if (this.isPlaying && this.talkVideoEl && this.currentTalkUrl) {
        // Start elke beurt op een willekeurig punt in de praat-loop: oogt minder repetitief.
        const dur = this.talkVideoEl.duration;
        if (Number.isFinite(dur) && dur > 1) {
          this.talkVideoEl.currentTime = Math.random() * (dur - 0.5);
        }
        this.talkVideoEl.play().catch(() => {});
      }
      if (!this.isPlaying) {
        this.audioLevel = 0;
        this.smoothedLevel = 0;
        this.setTalkVisible(false);
        if (this.talkVideoEl) this.talkVideoEl.pause();
        if (this.portraitEl) {
          this.portraitEl.style.scale = "";
          this.portraitEl.style.translate = "";
        }
        this.clearCanvas();
      }
    }

    setAudioLevel(level) {
      this.audioLevel = Math.max(0, Math.min(1, Number(level) || 0));
    }

    showVideoMode(active) {
      this.videoActive = Boolean(active);
      if (this.videoEl) {
        this.videoEl.classList.toggle("is-visible", this.videoActive);
      }
      if (this.streamBadgeEl) {
        this.streamBadgeEl.classList.toggle("hidden", !this.videoActive);
      }
      if (this.videoActive) {
        this.clearCanvas();
      }
    }

    stopVideo() {
      this.showVideoMode(false);
      if (this.videoEl) {
        this.videoEl.onplaying = null;
        this.videoEl.onended = null;
        this.videoEl.onerror = null;
        this.videoEl.pause();
        this.videoEl.removeAttribute("src");
        this.videoEl.load();
      }
    }

    clearCanvas() {
      if (!this.ctx || !this.canvas) return;
      this.ctx.clearRect(0, 0, this.canvas.width, this.canvas.height);
    }

    resizeIfNeeded() {
      if (!this.canvas) return;
      const rect = this.canvas.getBoundingClientRect();
      if (rect.width === 0 || rect.height === 0) return;
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const w = Math.round(rect.width * dpr);
      const h = Math.round(rect.height * dpr);
      if (this.canvas.width !== w || this.canvas.height !== h) {
        this.canvas.width = w;
        this.canvas.height = h;
      }
    }

    updateTalkGate(now) {
      if (!this.isPlaying || !this.currentTalkUrl) return false;
      // Hysterese: praten zodra er stem is, pas na een korte pauze terug naar idle.
      if (this.audioLevel > 0.07) this.lastVoiceAt = now;
      this.setTalkVisible(now - this.lastVoiceAt < 260);
      return true;
    }

    animatePortrait(level) {
      if (!this.portraitEl || this.currentTalkUrl) return;
      // Subtiele hoofdbeweging op de stem wanneer er (nog) geen praat-loop is.
      this.portraitEl.style.scale = String(1 + level * 0.014);
      this.portraitEl.style.translate = `0 ${(-level * 3).toFixed(2)}px`;
    }

    draw(now) {
      const hasTalkLoop = this.updateTalkGate(now);
      if (!this.ctx || !this.canvas) return;
      if (!this.isPlaying || this.videoActive || hasTalkLoop) {
        if (this.smoothedLevel > 0.005) {
          this.smoothedLevel = 0;
          this.clearCanvas();
        }
        return;
      }

      this.resizeIfNeeded();
      const ctx = this.ctx;
      const w = this.canvas.width;
      const h = this.canvas.height;
      if (w === 0 || h === 0) return;

      ctx.clearRect(0, 0, w, h);

      // Gebruik echte audio-amplitude vanuit AnalyserNode (of subtiele fallback-puls bij browser TTS)
      const target = this.audioLevel;
      this.smoothedLevel += (target - this.smoothedLevel) * 0.36;
      const level = this.smoothedLevel;
      this.animatePortrait(level);
      if (level < 0.01) return;

      const t = now * 0.001 + this.phaseOffset;
      const scale = Math.min(w / 480, h / 270);

      // 1. Subtiele Teams-gloed langs de onderrand die ademt op de stem
      const grad = ctx.createLinearGradient(0, h * 0.62, 0, h);
      grad.addColorStop(0, "rgba(0, 0, 0, 0)");
      grad.addColorStop(1, `${this.accent}${Math.round(45 + level * 95).toString(16).padStart(2, "0")}`);
      ctx.fillStyle = grad;
      ctx.fillRect(0, h * 0.62, w, h * 0.38);

      // 2. Strakke live audio-visualizer balken rechtsonder (boven de nameplate-zone)
      const barCount = 19;
      const spacing = 7 * scale;
      const barWidth = 3.2 * scale;
      const totalWidth = (barCount - 1) * spacing;
      const startX = w * 0.5 - totalWidth * 0.5;
      const baseY = h - 18 * scale;

      ctx.save();
      ctx.fillStyle = this.accent;
      ctx.shadowColor = this.accent;
      ctx.shadowBlur = 10 * scale;

      for (let i = 0; i < barCount; i++) {
        const centerFactor = 1 - Math.abs(i - (barCount - 1) / 2) / ((barCount - 1) / 2);
        const harmonic = 0.55 + 0.45 * Math.sin(t * 14 + i * 0.72);
        const barH = Math.max(3 * scale, level * harmonic * (0.35 + 0.65 * centerFactor) * 32 * scale);
        ctx.beginPath();
        ctx.roundRect(startX + i * spacing - barWidth * 0.5, baseY - barH, barWidth, barH, 2 * scale);
        ctx.fill();
      }
      ctx.restore();
    }
  }

  class AvatarStage {
    constructor() {
      this.tiles = {};
      ["gemini", "claude", "custom"].forEach((id) => {
        this.tiles[id] = new TileVisualizer(id);
      });
      this._rafId = null;
      this._loop = this._loop.bind(this);
      this.start();
    }

    start() {
      if (!this._rafId) {
        this._rafId = requestAnimationFrame(this._loop);
      }
    }

    _loop(now) {
      Object.values(this.tiles).forEach((tile) => tile.draw(now));
      this._rafId = requestAnimationFrame(this._loop);
    }

    updatePortrait(speakerId, url) {
      const tile = this.tiles[speakerId];
      if (tile && url) tile.setPortraitUrl(url);
    }

    updateIdleVideo(speakerId, url) {
      const tile = this.tiles[speakerId];
      if (tile) tile.setIdleVideoUrl(url);
    }

    updateTalkVideo(speakerId, url) {
      const tile = this.tiles[speakerId];
      if (tile) tile.setTalkVideoUrl(url);
    }

    setPlaying(speakerId, isPlaying) {
      Object.entries(this.tiles).forEach(([id, tile]) => {
        tile.setPlaying(id === speakerId && isPlaying);
      });
    }

    setAudioLevel(speakerId, level) {
      const tile = this.tiles[speakerId];
      if (tile) tile.setAudioLevel(level);
    }

    clearAll() {
      Object.values(this.tiles).forEach((tile) => {
        tile.setPlaying(false);
        tile.stopVideo();
      });
    }

    getVideoElement(speakerId) {
      const tile = this.tiles[speakerId];
      return tile ? tile.videoEl : null;
    }

    setVideoMode(speakerId, active) {
      const tile = this.tiles[speakerId];
      if (tile) tile.showVideoMode(active);
    }

    stopVideo(speakerId) {
      const tile = this.tiles[speakerId];
      if (tile) tile.stopVideo();
    }
  }

  window.RoundtableAvatarStage = AvatarStage;
})();
