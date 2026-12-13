# Roundtable

A local, Teams-style multi-agent discussion panel. Orchestrate structured, concise roundtables between you, Gemini, Claude, and other LLMs—without agents talking over each other.

---

Lokaal gestructureerd AI-discussiepanel met een **Python FastAPI + WebSocket** backend en een op **Microsoft Teams** geïnspireerde video-call webinterface (Light & Dark mode).

Jij bent de menselijke gespreksleider. De centrale `PanelOrchestrator` beheert de gedeelde gesprekstijdlijn, voorkomt dat AI-agents door elkaar praten via een **beurt- en audio-lock** (`speech_done` + fallback-timeout) en dwingt strikte **Caveman-regels** af (geen begroetingen, geen beleefdheidsfranje, direct ter zake, maximaal 3–4 zinnen per beurt).

## Belangrijkste functies (v2)

- **Microsoft Teams-call interface**: 16:9 deelnemertegels (Jij, Gemini, Claude) met actieve-spreker rand en subtiele schaling, zwevende Teams-toolbar onderaan, inklapbare vergaderchat-zijbalk rechts en een **Light / Dark mode** schakelaar (`localStorage`).
- **Geanimeerde avatars + Spraak (TTS & STT)**:
  - Expressieve Canvas-avatars met oogknipperen, lip-sync mondbeweging en geluidsgolf-animatie zolang een deelnemer spreekt.
  - **Text-to-Speech (Web Speech API)** met twee onderscheidende stemprofielen voor Gemini en Claude, plus een **WebSocket audio-lock** zodat de volgende spreker in een ronde wacht op `speech_done` (met fallback-timeout bij mute).
  - **Speech-to-Text (microfoon)** in de zwevende toolbar om direct in te spreken.
- **Google Colab GPU Avatar Bridge (`colab/`)**:
  - Kant-en-klaar Jupyter Notebook [`colab/avatar_gpu_worker.ipynb`](colab/avatar_gpu_worker.ipynb) om op een Colab-GPU een FastAPI `/render_avatar`-worker met Cloudflare/ngrok-tunnel te draaien.
  - Vul `AVATAR_WORKER_URL` in via de **Instellingen**-modal of als environment-variabele; Roundtable schakelt dan automatisch over van de lokale avatar naar de Colab-stream/frames.

## Mappenstructuur

```text
ai-discussion-panel/
├── backend/
│   ├── __init__.py
│   ├── avatar_bridge.py # Client voor externe Colab GPU Avatar Worker (AVATAR_WORKER_URL)
│   ├── main.py          # FastAPI-server, settings API & WebSocket (/ws) met audio-lock
│   └── orchestrator.py  # PanelOrchestrator, tijdlijn, Caveman-prompt, audio-lock & providers
├── colab/
│   └── avatar_gpu_worker.ipynb  # Google Colab GPU notebook voor neurale/3D avatar-rendering
├── frontend/
│   ├── index.html       # Microsoft Teams v2 video-call interface + Instellingen modal
│   ├── styles.css       # Light & Dark Teams-thema's, 16:9 stage & zwevende toolbar
│   ├── avatars.js       # Geanimeerde Canvas-avatars + Colab <video>/frame-speler
│   └── app.js           # WebSocket-client, TTS audio-lock, STT microfoon & thema-opslag
├── requirements.txt
├── run.py               # Startscript (start server + opent browser)
├── LICENSE
└── README.md
```

## Lokaal starten

```bash
cd "ai-discussion-panel"
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python run.py
```

De server start standaard op `http://127.0.0.1:8000` en opent automatisch in je browser.

### Handige opties & environment-variabelen

- Andere poort: `python run.py --port 8080`
- Zonder automatisch openen van de browser: `python run.py --no-browser`
- Auto-reload voor ontwikkeling: `python run.py --reload`
- Live LLM-providers: stel `GEMINI_API_KEY` (of `GEMINI_OAUTH_TOKEN`) en/of `ANTHROPIC_API_KEY` (of `CLAUDE_OAUTH_TOKEN`) in (of vul ze tijdelijk in via **Opties** in de toolbar).
- Google Colab GPU Avatar Worker: stel `AVATAR_WORKER_URL=https://<jouw-tunnel-url>` in of plak de URL in **Opties** in de toolbar.
