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


  // ---------------------------------------------------------------------------
  // Viseme-engine: echte mond- en oogbeelden (visemes/<naam>/atlas) worden live
  // gekozen op basis van de klank van de stem en over het portret getekend.
  // ---------------------------------------------------------------------------
  const pick = (arr) => arr[Math.floor(Math.random() * arr.length)];

  class VisemeFace {
    constructor(tile) {
      this.tile = tile;
      this.ready = false;
      this.url = "";
      this.canvas = null;
      this.ctx = null;
      this.manifest = null;
      this.baseImg = null;
      this.frames = {};
      this.mouth = null;
      this.prevMouth = null;
      this.mouthChangedAt = 0;
      this.eyes = null;
      this.blinkStart = 0;
      this.nextBlinkAt = performance.now() + 1500 + Math.random() * 2500;
      this.browUntil = 0;
      this.lastBrowAt = 0;
      this.dirty = true;
    }

    async load(url) {
      if (!url || url === this.url) return;
      this.url = url;
      this.ready = false;
      const base = url.substring(0, url.lastIndexOf("/") + 1);
      const manifest = await (await fetch(url)).json();
      const loadImg = (src) =>
        new Promise((resolve, reject) => {
          const img = new Image();
          img.onload = () => resolve(img);
          img.onerror = reject;
          img.src = base + src;
        });
      const [baseImg, ...frameImgs] = await Promise.all([
        loadImg(manifest.base),
        ...Object.values(manifest.frames).map((f) => loadImg(f.src)),
      ]);
      this.manifest = manifest;
      this.baseImg = baseImg;
      this.frames = {};
      Object.keys(manifest.frames).forEach((name, i) => {
        this.frames[name] = { img: frameImgs[i], zone: manifest.zones[manifest.frames[name].zone] };
      });
      if (!this.canvas) {
        this.canvas = document.createElement("canvas");
        this.canvas.className = "viseme-canvas avatar-alive";
        const media = this.tile.portraitEl ? this.tile.portraitEl.parentElement : null;
        if (media) media.insertBefore(this.canvas, this.tile.portraitEl.nextSibling);
        this.ctx = this.canvas.getContext("2d");
      }
      this.canvas.width = manifest.width;
      this.canvas.height = manifest.height;
      this.ready = true;
      this.dirty = true;
      if (this.tile.portraitEl) this.tile.portraitEl.style.visibility = "hidden";
    }

    chooseMouth(f, now) {
      // f: { level 0..1, low, mid, high } (gemiddelde energie per frequentieband, 0..1)
      if (f.level < 0.06) {
        // Korte stilte na een open mond: heel even de lippen op elkaar (zoals bij m/b/p).
        if (this.mouth && this.mouth !== "02_mbp" && now - this.mouthChangedAt < 400 && Math.random() < 0.25) {
          return "02_mbp";
        }
        return null;
      }
      // Automatische volumeregeling: openheid relatief t.o.v. de recente piek van deze stem.
      this.peak = Math.max(f.level, (this.peak || 0.3) * 0.996);
      const open = Math.min(1, Math.max(0, (f.level / Math.max(this.peak, 0.15) - 0.2) / 0.75));
      const total = f.low + f.mid + f.high + 1e-6;
      const lo = f.low / total;
      const mi = f.mid / total;
      const hi = f.high / total;
      if (hi > 0.36 && open < 0.5) return pick(["12_s", "12_s", "03_fv", "04_th"]);
      if (lo > 0.58 && mi < 0.28) return open > 0.55 ? "10_oh" : "11_oo";
      if (mi > 0.4) return open > 0.6 ? "09_eh" : "08_ee";
      if (open > 0.88) return pick(["06_aa", "06_aa", "09_eh"]);
      if (open > 0.6) return pick(["07_ah", "09_eh", "06_aa", "10_oh"]);
      if (open > 0.3) return pick(["07_ah", "13_r", "05_l", "08_ee"]);
      return pick(["12_s", "05_l", "02_mbp", "07_ah"]);
    }

    update(now, playing, features) {
      if (!this.ready) return;
      // Mond: nieuwe stand hooguit elke ~75 ms (12-13 per seconde, zoals echte lipsync-animatie).
      if (now - this.mouthChangedAt > 75) {
        const target = playing ? this.chooseMouth(features, now) : null;
        if (target !== this.mouth) {
          this.prevMouth = this.mouth;
          this.mouth = target;
          this.mouthChangedAt = now;
          this.dirty = true;
        }
      }
      // Knipperen: half -> dicht -> half -> open, op een natuurlijk willekeurig ritme.
      let eyes = null;
      if (now >= this.nextBlinkAt) {
        if (!this.blinkStart) this.blinkStart = now;
        const t = now - this.blinkStart;
        if (t < 45) eyes = "14_eyes_half";
        else if (t < 135) eyes = "15_eyes_closed";
        else if (t < 185) eyes = "14_eyes_half";
        else {
          this.blinkStart = 0;
          this.nextBlinkAt = now + (Math.random() < 0.15 ? 250 : 2200 + Math.random() * 4200);
        }
      } else if (playing && features.level > 0.62 && now - this.lastBrowAt > 4500 && Math.random() < 0.04) {
        this.browUntil = now + 420;
        this.lastBrowAt = now;
      }
      if (!eyes && now < this.browUntil) eyes = "16_brows_up";
      if (eyes !== this.eyes) {
        this.eyes = eyes;
        this.dirty = true;
      }
      const blending = now - this.mouthChangedAt < 45;
      if (this.dirty || blending) this.render(now, blending);
    }

    drawFrame(name, alpha = 1) {
      const fr = name && this.frames[name];
      if (!fr) return;
      this.ctx.globalAlpha = alpha;
      this.ctx.drawImage(fr.img, fr.zone.x, fr.zone.y);
      this.ctx.globalAlpha = 1;
    }

    render(now, blending) {
      const ctx = this.ctx;
      ctx.drawImage(this.baseImg, 0, 0);
      if (blending && this.prevMouth !== this.mouth) {
        const p = Math.min(1, (now - this.mouthChangedAt) / 45);
        this.drawFrame(this.prevMouth, 1 - p);
        this.drawFrame(this.mouth, p);
      } else {
        this.drawFrame(this.mouth);
      }
      this.drawFrame(this.eyes);
      this.dirty = false;
    }
  }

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
      this.features = { level: 0, low: 0, mid: 0, high: 0 };
      this.face = new VisemeFace(this);
    }

    setVisemeUrl(url) {
      if (!url) return;
      this.face.load(url).catch(() => {
        this.face.ready = false;
      });
    }

    setAudioFeatures(features) {
      if (features) this.features = features;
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
        if (this.face.canvas) {
          this.face.canvas.style.scale = "";
          this.face.canvas.style.translate = "";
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
      if (this.face.ready && this.face.canvas) {
        this.face.canvas.style.scale = String(1 + level * 0.01);
        this.face.canvas.style.translate = `0 ${(-level * 2.5).toFixed(2)}px`;
        return;
      }
      if (!this.portraitEl || this.currentTalkUrl) return;
      // Subtiele hoofdbeweging op de stem wanneer er (nog) geen praat-loop is.
      this.portraitEl.style.scale = String(1 + level * 0.014);
      this.portraitEl.style.translate = `0 ${(-level * 3).toFixed(2)}px`;
    }

    draw(now) {
      if (this.face.ready) {
        this.face.update(now, this.isPlaying && !this.videoActive, this.features);
      }
      const hasTalkLoop = !this.face.ready && this.updateTalkGate(now);
      if (!this.ctx || !this.canvas) return;
      if (this.face.ready && this.isPlaying && !this.videoActive) {
        // Geen balkjes over het gezicht: alleen het gezicht beweegt subtiel mee.
        this.smoothedLevel += (this.audioLevel - this.smoothedLevel) * 0.36;
        this.animatePortrait(this.smoothedLevel);
        return;
      }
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
      window.__roundtableAvatars = this; // handig voor debuggen in de console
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

    updateVisemes(speakerId, url) {
      const tile = this.tiles[speakerId];
      if (tile) tile.setVisemeUrl(url);
    }

    hasVisemes(speakerId) {
      const tile = this.tiles[speakerId];
      return Boolean(tile && tile.face.ready);
    }

    setAudioFeatures(speakerId, features) {
      const tile = this.tiles[speakerId];
      if (tile) tile.setAudioFeatures(features);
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
