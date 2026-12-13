/**
 * Roundtable v3 — Geanimeerde Canvas Avatars met Real-Time Web Audio API Lip-Sync
 * + Google Colab GPU Stream Controller.
 *
 * Ondersteunt Jij, Gemini, Claude en de optionele 3e deelnemer (ChatGPT / Custom).
 * Wanneer `setAudioLevel(speakerId, level)` live RMS-amplitude vanuit een `AnalyserNode`
 * aanlevert, bewegen mond, gloed en geluidsgolf exact mee op het neurale audiosignaal.
 */

(() => {
  "use strict";

  const PROFILES = {
    user: {
      bgTop: "#20233a",
      bgBottom: "#141626",
      glow: "#818cf8",
      accent: "#6366f1",
      jacket: "#3730a3",
      skin: "#f1c7a6",
      skinShade: "#dca782",
      hair: "#27232f",
      glasses: false,
      visor: false,
      headset: false,
    },
    gemini: {
      bgTop: "#0e293d",
      bgBottom: "#0a1724",
      glow: "#38bdf8",
      accent: "#0ea5e9",
      jacket: "#0c4a6e",
      skin: "#e6eef7",
      skinShade: "#c6d7eb",
      hair: "#1e3a5f",
      glasses: false,
      visor: true,
      headset: false,
    },
    claude: {
      bgTop: "#362018",
      bgBottom: "#1d120e",
      glow: "#fb923c",
      accent: "#f97316",
      jacket: "#7c2d12",
      skin: "#f5d0b5",
      skinShade: "#deb090",
      hair: "#3c241b",
      glasses: true,
      visor: false,
      headset: false,
    },
    custom: {
      bgTop: "#112f29",
      bgBottom: "#0b1c19",
      glow: "#10b981",
      accent: "#059669",
      jacket: "#065f46",
      skin: "#e9d4c2",
      skinShade: "#ceb29b",
      hair: "#1f2e2b",
      glasses: false,
      visor: false,
      headset: true,
    },
  };

  class AvatarRenderer {
    constructor(speakerId, canvasEl, videoEl, frameEl, streamBadgeEl) {
      this.speakerId = speakerId;
      this.canvas = canvasEl;
      this.ctx = canvasEl ? canvasEl.getContext("2d") : null;
      this.videoEl = videoEl;
      this.frameEl = frameEl;
      this.streamBadgeEl = streamBadgeEl;
      this.profile = PROFILES[speakerId] || PROFILES.custom;

      this.speaking = false;
      this.thinking = false;
      this.externalAudioLevel = null; // 0..1 vanuit Web Audio API AnalyserNode, of null voor synthetisch
      this.mouthLevel = 0;
      this.targetMouth = 0;
      this.blinkProgress = 0;
      this.nextBlinkAt = performance.now() + 1800 + Math.random() * 2800;
      this.phaseOffset = Math.random() * Math.PI * 2;

      this.frameTimer = null;
      this.colabActive = false;
    }

    setActivity({ speaking = false, thinking = false } = {}) {
      this.speaking = Boolean(speaking);
      this.thinking = Boolean(thinking);
      if (!this.speaking) {
        this.externalAudioLevel = null;
      }
      if (!this.speaking && !this.thinking) {
        this.stopColabMedia();
      }
    }

    setAudioLevel(level) {
      if (level === null || level === undefined) {
        this.externalAudioLevel = null;
        return;
      }
      this.externalAudioLevel = Math.max(0, Math.min(1, Number(level) || 0));
    }

    playColabMedia(media) {
      this.stopColabMedia();
      if (!media) return false;

      if (media.video_url && this.videoEl) {
        this.colabActive = true;
        this.videoEl.src = media.video_url;
        this.videoEl.loop = true;
        this.videoEl.classList.remove("hidden");
        if (this.canvas) this.canvas.classList.add("hidden");
        if (this.streamBadgeEl) this.streamBadgeEl.classList.remove("hidden");
        this.videoEl.play().catch(() => {
          this.stopColabMedia();
        });
        return true;
      }

      if (Array.isArray(media.frames) && media.frames.length > 0 && this.frameEl) {
        this.colabActive = true;
        const fps = Math.max(4, Math.min(30, Number(media.fps) || 10));
        let frameIndex = 0;
        this.frameEl.src = media.frames[0];
        this.frameEl.classList.remove("hidden");
        if (this.canvas) this.canvas.classList.add("hidden");
        if (this.streamBadgeEl) this.streamBadgeEl.classList.remove("hidden");

        this.frameTimer = setInterval(() => {
          frameIndex = (frameIndex + 1) % media.frames.length;
          this.frameEl.src = media.frames[frameIndex];
        }, Math.round(1000 / fps));
        return true;
      }

      return false;
    }

    stopColabMedia() {
      if (this.frameTimer) {
        clearInterval(this.frameTimer);
        this.frameTimer = null;
      }
      if (this.videoEl) {
        this.videoEl.pause();
        this.videoEl.removeAttribute("src");
        this.videoEl.classList.add("hidden");
      }
      if (this.frameEl) {
        this.frameEl.classList.add("hidden");
      }
      if (this.canvas) {
        this.canvas.classList.remove("hidden");
      }
      if (this.streamBadgeEl) {
        this.streamBadgeEl.classList.add("hidden");
      }
      this.colabActive = false;
    }

    resizeIfNeeded() {
      if (!this.canvas) return;
      const rect = this.canvas.getBoundingClientRect();
      if (rect.width === 0 || rect.height === 0) return;
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const targetW = Math.round(rect.width * dpr);
      const targetH = Math.round(rect.height * dpr);
      if (this.canvas.width !== targetW || this.canvas.height !== targetH) {
        this.canvas.width = targetW;
        this.canvas.height = targetH;
      }
    }

    draw(now) {
      if (!this.ctx || !this.canvas || this.colabActive) return;
      this.resizeIfNeeded();

      const ctx = this.ctx;
      const w = this.canvas.width;
      const h = this.canvas.height;
      if (w === 0 || h === 0) return;

      const t = now * 0.001 + this.phaseOffset;
      const p = this.profile;

      if (now >= this.nextBlinkAt) {
        this.blinkProgress = 1;
        this.nextBlinkAt = now + 2600 + Math.random() * 3600;
      }
      if (this.blinkProgress > 0) {
        this.blinkProgress = Math.max(0, this.blinkProgress - 0.14);
      }
      const eyeOpen = this.blinkProgress > 0.35 ? 0.12 : 1;

      if (this.speaking) {
        if (this.externalAudioLevel !== null) {
          // Real-time audio-reactieve lip-sync vanuit Web Audio API AnalyserNode
          this.targetMouth = Math.min(1, this.externalAudioLevel * 1.15);
        } else {
          // Synthetische fallback-cadans (bijv. offline browser TTS of microfoon-puls)
          const cadence =
            Math.abs(Math.sin(t * 11.5)) * 0.55 +
            Math.abs(Math.sin(t * 17.3 + 0.9)) * 0.3 +
            Math.abs(Math.cos(t * 6.2)) * 0.25;
          this.targetMouth = Math.min(1, 0.18 + cadence * 0.82);
        }
      } else if (this.thinking) {
        this.targetMouth = 0.05 + Math.abs(Math.sin(t * 3.1)) * 0.05;
      } else {
        this.targetMouth = 0;
      }

      const smoothing = this.externalAudioLevel !== null ? 0.42 : 0.28;
      this.mouthLevel += (this.targetMouth - this.mouthLevel) * smoothing;

      // 1. Studio achtergrondgradient
      const bgGrad = ctx.createLinearGradient(0, 0, 0, h);
      bgGrad.addColorStop(0, p.bgTop);
      bgGrad.addColorStop(1, p.bgBottom);
      ctx.fillStyle = bgGrad;
      ctx.fillRect(0, 0, w, h);

      const cx = w * 0.5;
      const cy = h * 0.49;
      const scale = Math.min(w / 480, h / 270);
      const bobY = Math.sin(t * 1.8) * 3.2 * scale + (this.speaking ? this.mouthLevel * 2.4 * scale : 0);

      const haloRadius = (118 + (this.speaking ? this.mouthLevel * 32 : 0)) * scale;
      const halo = ctx.createRadialGradient(cx, cy - 8 * scale, 10 * scale, cx, cy - 8 * scale, haloRadius);
      halo.addColorStop(0, this.speaking ? `${p.glow}62` : `${p.glow}24`);
      halo.addColorStop(1, "rgba(0,0,0,0)");
      ctx.fillStyle = halo;
      ctx.beginPath();
      ctx.arc(cx, cy - 8 * scale, haloRadius, 0, Math.PI * 2);
      ctx.fill();

      // 2. Live geluidsgolf-ringen rondom avatar bij spreken
      if (this.speaking) {
        ctx.save();
        for (let i = 0; i < 2; i++) {
          const ringR = (84 + i * 18 + this.mouthLevel * 16) * scale;
          ctx.strokeStyle = i === 0 ? `${p.glow}80` : `${p.glow}35`;
          ctx.lineWidth = (2.4 - i * 0.8) * scale;
          ctx.beginPath();
          ctx.arc(cx, cy - 4 * scale + bobY * 0.4, ringR, 0, Math.PI * 2);
          ctx.stroke();
        }
        ctx.restore();
      }

      // 3. Schouders & jasje
      ctx.save();
      ctx.translate(cx, cy + bobY);

      ctx.fillStyle = p.jacket;
      ctx.beginPath();
      ctx.ellipse(0, 126 * scale, 106 * scale, 74 * scale, 0, Math.PI, Math.PI * 2);
      ctx.fill();

      ctx.strokeStyle = p.glow;
      ctx.lineWidth = 2.6 * scale;
      ctx.beginPath();
      ctx.moveTo(-26 * scale, 64 * scale);
      ctx.lineTo(0, 92 * scale);
      ctx.lineTo(26 * scale, 64 * scale);
      ctx.stroke();

      // Nek
      ctx.fillStyle = p.skinShade;
      ctx.beginPath();
      ctx.roundRect(-16 * scale, 34 * scale, 32 * scale, 36 * scale, 12 * scale);
      ctx.fill();

      // 4. Hoofd & oren
      ctx.fillStyle = p.skin;
      ctx.beginPath();
      ctx.ellipse(0, -4 * scale, 48 * scale, 58 * scale, 0, 0, Math.PI * 2);
      ctx.fill();

      ctx.fillStyle = p.skinShade;
      ctx.beginPath();
      ctx.ellipse(-47 * scale, -2 * scale, 7 * scale, 13 * scale, 0, 0, Math.PI * 2);
      ctx.ellipse(47 * scale, -2 * scale, 7 * scale, 13 * scale, 0, 0, Math.PI * 2);
      ctx.fill();

      // Haar
      ctx.fillStyle = p.hair;
      ctx.beginPath();
      ctx.ellipse(0, -34 * scale, 50 * scale, 34 * scale, 0, Math.PI, Math.PI * 2);
      ctx.lineTo(48 * scale, -18 * scale);
      ctx.quadraticCurveTo(22 * scale, -34 * scale, 0, -28 * scale);
      ctx.quadraticCurveTo(-26 * scale, -34 * scale, -48 * scale, -16 * scale);
      ctx.closePath();
      ctx.fill();

      // Wenkbrauwen
      const browLift = this.speaking ? -2.8 * this.mouthLevel * scale : 0;
      ctx.strokeStyle = p.hair;
      ctx.lineWidth = 3 * scale;
      ctx.lineCap = "round";
      ctx.beginPath();
      ctx.moveTo(-27 * scale, -20 * scale + browLift);
      ctx.quadraticCurveTo(-17 * scale, -24 * scale + browLift, -8 * scale, -20 * scale + browLift);
      ctx.moveTo(8 * scale, -20 * scale + browLift);
      ctx.quadraticCurveTo(17 * scale, -24 * scale + browLift, 27 * scale, -20 * scale + browLift);
      ctx.stroke();

      // Ogen
      const eyeY = -8 * scale;
      const eyeRx = 6.2 * scale;
      const eyeRy = Math.max(1.2 * scale, 6.2 * scale * eyeOpen);
      ctx.fillStyle = "#181b26";
      ctx.beginPath();
      ctx.ellipse(-18 * scale, eyeY, eyeRx, eyeRy, 0, 0, Math.PI * 2);
      ctx.ellipse(18 * scale, eyeY, eyeRx, eyeRy, 0, 0, Math.PI * 2);
      ctx.fill();

      if (eyeOpen > 0.5) {
        ctx.fillStyle = "#ffffff";
        ctx.beginPath();
        ctx.arc(-16 * scale, eyeY - 2 * scale, 1.9 * scale, 0, Math.PI * 2);
        ctx.arc(20 * scale, eyeY - 2 * scale, 1.9 * scale, 0, Math.PI * 2);
        ctx.fill();
      }

      // Persoonlijke accenten per panellid
      if (p.visor) {
        ctx.strokeStyle = `${p.glow}cc`;
        ctx.lineWidth = 2.2 * scale;
        ctx.beginPath();
        ctx.roundRect(-34 * scale, -17 * scale, 68 * scale, 18 * scale, 8 * scale);
        ctx.stroke();
      } else if (p.glasses) {
        ctx.strokeStyle = "#5c3424";
        ctx.lineWidth = 2.2 * scale;
        ctx.beginPath();
        ctx.roundRect(-31 * scale, -17 * scale, 26 * scale, 18 * scale, 6 * scale);
        ctx.roundRect(5 * scale, -17 * scale, 26 * scale, 18 * scale, 6 * scale);
        ctx.moveTo(-5 * scale, -8 * scale);
        ctx.lineTo(5 * scale, -8 * scale);
        ctx.stroke();
      } else if (p.headset) {
        ctx.strokeStyle = `${p.glow}cc`;
        ctx.lineWidth = 2.6 * scale;
        ctx.beginPath();
        ctx.arc(0, -10 * scale, 52 * scale, Math.PI * 1.12, Math.PI * 1.88);
        ctx.stroke();
      }

      // Neus
      ctx.strokeStyle = p.skinShade;
      ctx.lineWidth = 2.4 * scale;
      ctx.beginPath();
      ctx.moveTo(0, -4 * scale);
      ctx.lineTo(-2 * scale, 10 * scale);
      ctx.lineTo(3 * scale, 11 * scale);
      ctx.stroke();

      // 5. Geanimeerde mond (live Web Audio API lip-sync)
      const mouthY = 26 * scale;
      if (this.mouthLevel > 0.06) {
        const mouthW = (13 + this.mouthLevel * 10) * scale;
        const mouthH = (2.8 + this.mouthLevel * 13.5) * scale;
        ctx.fillStyle = "#3a1922";
        ctx.beginPath();
        ctx.ellipse(0, mouthY, mouthW, mouthH, 0, 0, Math.PI * 2);
        ctx.fill();

        if (this.mouthLevel > 0.32) {
          ctx.fillStyle = "#f8fafc";
          ctx.beginPath();
          ctx.roundRect(-mouthW * 0.55, mouthY - mouthH * 0.72, mouthW * 1.1, mouthH * 0.38, 2 * scale);
          ctx.fill();
        }
      } else {
        ctx.strokeStyle = "#7a4440";
        ctx.lineWidth = 2.8 * scale;
        ctx.lineCap = "round";
        ctx.beginPath();
        ctx.moveTo(-13 * scale, mouthY);
        ctx.quadraticCurveTo(0, mouthY + 4.5 * scale, 13 * scale, mouthY);
        ctx.stroke();
      }

      ctx.restore();

      // 6. Live geluidsgolf-balken onderaan de tegel bij actief spreken
      if (this.speaking) {
        const barCount = 15;
        const barSpacing = 8 * scale;
        const totalW = (barCount - 1) * barSpacing;
        const startX = cx - totalW * 0.5;
        const baseY = h - 24 * scale;

        ctx.save();
        ctx.fillStyle = `${p.glow}cc`;
        for (let i = 0; i < barCount; i++) {
          const distCenter = 1 - Math.abs(i - (barCount - 1) / 2) / (barCount / 2);
          const wave = Math.abs(Math.sin(t * 10 + i * 0.7)) * this.mouthLevel * distCenter;
          const barH = Math.max(3 * scale, wave * 26 * scale);
          ctx.beginPath();
          ctx.roundRect(startX + i * barSpacing - 2 * scale, baseY - barH, 4 * scale, barH, 2 * scale);
          ctx.fill();
        }
        ctx.restore();
      }
    }
  }

  class AvatarStage {
    constructor() {
      this.renderers = {};
      ["user", "gemini", "claude", "custom"].forEach((id) => {
        this.renderers[id] = new AvatarRenderer(
          id,
          document.getElementById(`canvas-${id}`),
          document.getElementById(`video-${id}`),
          document.getElementById(`frame-${id}`),
          document.getElementById(`stream-badge-${id}`)
        );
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
      Object.values(this.renderers).forEach((renderer) => renderer.draw(now));
      this._rafId = requestAnimationFrame(this._loop);
    }

    setSpeakerActivity(activeSpeaker, phase) {
      Object.entries(this.renderers).forEach(([id, renderer]) => {
        if (id === activeSpeaker) {
          renderer.setActivity({
            speaking: phase === "speaking",
            thinking: phase === "thinking",
          });
        } else {
          renderer.setActivity({ speaking: false, thinking: false });
        }
      });
    }

    setAudioLevel(speakerId, level) {
      const renderer = this.renderers[speakerId];
      if (renderer) {
        renderer.setAudioLevel(level);
      }
    }

    clearAllAudioLevels() {
      Object.values(this.renderers).forEach((renderer) => renderer.setAudioLevel(null));
    }

    pulseUser(durationMs = 1000) {
      const userRenderer = this.renderers.user;
      if (!userRenderer) return;
      userRenderer.setActivity({ speaking: true, thinking: false });
      setTimeout(() => {
        userRenderer.setActivity({ speaking: false, thinking: false });
      }, durationMs);
    }

    playColabMedia(speakerId, media) {
      const renderer = this.renderers[speakerId];
      if (!renderer || !media) return false;
      return renderer.playColabMedia(media);
    }

    stopAllColabMedia() {
      Object.values(this.renderers).forEach((renderer) => renderer.stopColabMedia());
    }
  }

  window.RoundtableAvatarStage = AvatarStage;
})();
