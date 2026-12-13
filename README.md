# Roundtable

A local, Teams-style multi-agent discussion panel. Orchestrate structured, concise roundtables between you, Gemini, Claude, and other LLMs—without agents talking over each other.

---

Lokaal gestructureerd AI-discussiepanel met een **Microsoft Teams** video-call ervaring (Light & Dark mode), **echte live webcam** in jouw tegel, **twee-pistes fotorealistische avatars** (Google Colab MuseTalk GPU of strakke lokale fallback zonder 2D cartoons), **neurale stemmen (`edge-tts`)**, **Auto-Flow & Barge-in** en **Dual-Track LLM providers** (CLI, API, Ollama & Simulatie).

## Belangrijkste functies (v4)

- **Echte live webcam (`Jij`-tegel)**: gespiegelde 16:9 webcam-feed via `getUserMedia`, direct aan/uit te zetten met de Camera-knop in de toolbar (met strakke initialen-tegel wanneer de camera uitstaat).
- **Twee-pistes fotorealistische Avatars + AI-badge**:
  - Duidelijke `AI · Gemini`, `AI · Claude` (en optionele 3e deelnemer) badge op elke AI-tegel.
  - Eigen fotorealistische portretten via `frontend/assets/avatars/` (`gemini.jpg`, `claude.jpg`, `custom.jpg`) of rechtstreeks uploaden in **Opties**.
  - **Piste 1 (Colab GPU + MuseTalk):** rendert echte lip-sync MP4-video's met ingebouwde `edge-tts` audio op een Colab-GPU en speelt die vloeiend af in het `<video>`-element van de tegel.
  - **Piste 2 (Lokaal zonder GPU):** toont het fotorealistische portret met een subtiele Teams-spreekring en live Web Audio API `AnalyserNode` visualizer die uitsluitend oplicht op het ritme van de stem.
- **Exacte Audio/Animatie-synchronisatie**: tegelstatus verloopt strikt van `Denkt na...` (LLM bezig) → `Bereidt voor...` (TTS/Colab rendert) → spreekring/visualizer/video pas exact op het `playing`-event → `speech_done` pas bij `ended`.
- **Natuurlijke Auto-Flow, Naamherkenning & Barge-in**:
  - **Auto-Flow** (standaard AAN): `Enter` of **1,8 seconde stilte** via de microfoon start automatisch de AI-ronde; zodra het panel klaar is met spreken activeert de microfoon zichzelf weer.
  - **Naamherkenning**: begin je met *"Claude, ..."* of *"Gemini, ..."*, dan krijgt die deelnemer automatisch als eerste het woord.
  - **Barge-in (Onderbreken)**: druk op de **`Spatiebalk`** (buiten het tekstvak) of klik op **Onderbreken** om lopende audio/video en de huidige ronde onmiddellijk te stoppen zonder de geschiedenis te wissen.
- **Dual-Track LLM Providers**: kies per deelnemer tussen `mock` (Simulatie), `cli` (lokaal ingelogde `gemini` / `claude` CLI), `api` (Gemini / Anthropic / OpenAI) of `openai_compatible` (Ollama / DeepSeek / Grok / Azure).

## Lokaal starten

```bash
cd "ai-discussion-panel"
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python run.py
```

De server start standaard op `http://127.0.0.1:8000` en opent automatisch in je browser.

---

## Stappenplan: Piste 2 (Lokaal zonder GPU — direct klaar)

Wil je direct starten op je MacBook zonder externe GPU?
1. Start Roundtable lokaal met `python run.py`.
2. Klik onderaan op **Opties** → **Avatars** en upload optioneel je eigen fotorealistische portretfoto's voor **Gemini**, **Claude** (en eventueel **Deelnemer 3**). Ze worden direct opgeslagen in `frontend/assets/avatars/{agent}.jpg`.
3. Laat `AVATAR_WORKER_URL` leeg.
4. Kies per deelnemer je gewenste LLM-track (**Simulatie**, **Lokale CLI**, **Directe API** of **Ollama**) en je favoriete Vlaamse/Nederlandse of Engelse `edge-tts` stem.
5. Klik op **Opslaan** — tijdens het spreken licht het portret synchroon op met de neurale audio-visualizer.

---

## Stappenplan: Piste 1 (Google Colab GPU met MuseTalk lip-sync)

Wil je echte lip-sync MP4-video's laten renderen op een gratis of Pro Google Colab GPU (T4 / L4 / A100)?
1. Open [`colab/avatar_gpu_worker.ipynb`](colab/avatar_gpu_worker.ipynb) in **Google Colab** (kies via *Runtime → Change runtime type* een **GPU**, bijv. T4 of L4).
2. Voer de 5 cellen achter elkaar uit:
   - **Cel 1:** Controleert de GPU en clonet/pullt deze repo (`https://github.com/djrien-ai/roundtable.git`).
   - **Cel 2:** Installeert MuseTalk dependencies en downloadt de modelgewichten (met cache zodat herstarten snel gaat).
   - **Cel 3:** Laadt de referentie-portretten uit `frontend/assets/avatars/` (zet `UPLOAD_CUSTOM_PORTRAITS = True` als je ze in Colab wilt uploaden) en pre-computet de gezichts-latents.
   - **Cel 4:** Start de FastAPI MuseTalk worker op **poort 8000** (`/health`, `/render_avatar`, `/media/{clip_id}.mp4`) met automatische opruiming van oude clips en een veilige FFmpeg-fallback als er geen GPU is.
   - **Cel 5:** Start een gratis **Cloudflare Quick Tunnel** (`cloudflared`) en print een publieke URL zoals `https://xxxx.trycloudflare.com`.
3. Kopieer de geprinte `https://....trycloudflare.com` URL.
4. Open op je MacBook in Roundtable **Opties**, plak de URL bij **`AVATAR_WORKER_URL`**, klik op **Test** en vervolgens op **Opslaan**.
5. De statusbadge linksboven springt op **Piste 1 · MuseTalk GPU** — bij elke AI-beurt stuurt je MacBook de `edge-tts` MP3 naar Colab en speelt de gerenderde lip-sync MP4 direct af in de Teams-tegel.

---

## Modellen koppelen (CLI / API / Ollama)

- **CLI-modus (Consumentenspoor):** Installeer `gemini` CLI en/of `claude` CLI, log eenmalig in via je terminal en kies in **Opties** voor **Lokale CLI**.
- **Directe API-modus (Zakelijk spoor):** Vul sleutels in via **Opties** of plaats ze in `.env` (`GEMINI_API_KEY`, `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`).
- **OpenAI-compatible (Ollama / DeepSeek / Grok / Azure):** Kies **OpenAI-compatible**, vul de Base URL in (bijv. `http://localhost:11434/v1` voor Ollama) en de modelnaam (bijv. `llama3.2`).

Alle lokale instellingen (`config.local.json`) en API-keys (`.env`) staan in `.gitignore` en worden nooit gecommit.
