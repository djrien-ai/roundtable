# Roundtable

A local, Teams-style multi-agent discussion panel. Orchestrate structured, concise roundtables between you, Gemini, Claude, and other LLMs—without agents talking over each other.

---

Lokaal gestructureerd AI-discussiepanel met een **Python FastAPI + WebSocket** backend, **Dual-Track LLM providers** (CLI, directe API, Ollama/Custom en Simulatie), **neurale stemmen (`edge-tts`) met real-time lip-sync** en een op **Microsoft Teams** geïnspireerde video-call interface (Light & Dark mode).

Jij bent de menselijke gespreksleider. De centrale `PanelOrchestrator` beheert de gedeelde gesprekstijdlijn, voorkomt via een **beurt- en audio-lock** (`speech_done` + fallback-timeout) dat agents door elkaar praten en dwingt strikte **Caveman-regels** af (geen begroetingen, geen beleefdheidsfranje, direct ter zake, maximaal 3–4 zinnen per beurt).

## Belangrijkste functies (v3)

- **Dual-Track Provider-laag (`backend/providers/`)**:
  - **`mock` (Simulatiemodus)**: standaard fallback zodat de app direct werkt zonder configuratie.
  - **`cli` (Consumentenspoor — geen extra API-kosten)**: roept lokaal ingelogde `gemini` CLI en `claude` CLI aan via subprocess, inclusief heldere foutmeldingen als een CLI ontbreekt of niet is ingelogd.
  - **`api` (Zakelijk spoor)**: directe asynchrone API-calls voor **Google Gemini**, **Anthropic Claude** en **OpenAI** via `httpx`.
  - **`openai_compatible` (Universeel spoor)**: koppel **Ollama**, **DeepSeek**, **Grok (xAI)**, **Azure OpenAI** of **LM Studio** met een custom Base URL, modelnaam en optionele API-key.
  - **Auto-detectie (`/api/providers/status`)**: herkent automatisch welke lokale CLI's (`gemini`, `claude`), `.env`-keys en lokale Ollama-modellen beschikbaar zijn.
  - **Optionele 3e AI-deelnemer**: activeer in **Opties** een 3e panellid (bijv. ChatGPT, Ollama of DeepSeek) — het Teams-grid schakelt dan automatisch over naar een **2×2 layout**.
- **Neurale stemmen via `edge-tts` (`backend/tts.py`) + Audio-Lock**:
  - Natuurlijke Microsoft neurale stemmen per deelnemer (standaard Nederlands/Vlaams: `nl-BE-ArnaudNeural`, `nl-NL-FennaNeural`, `nl-BE-DenaNeural`, met 1-klik schakelaar naar Engels).
  - Real-time **Web Audio API `AnalyserNode`** lip-sync zodat de Canvas-avatars en geluidsgolven exact meebewegen met de stem.
  - Automatische fallback naar de browser Web Speech API wanneer de machine offline is, met behoud van de WebSocket **audio-lock**.
- **Microsoft Teams-call UI + Google Colab GPU brug (`colab/`)**:
  - 16:9 deelnemertegels, zwevende Teams-toolbar (Microfoon STT, Avatar, Stem, Beurten, Chat-zijbalk, Opties, Reset), Light/Dark mode (`localStorage`) en [`colab/avatar_gpu_worker.ipynb`](colab/avatar_gpu_worker.ipynb) via `AVATAR_WORKER_URL`.

## Mappenstructuur

```text
ai-discussion-panel/
├── backend/
│   ├── __init__.py
│   ├── models.py            # Tijdlijn, AgentConfig, ProviderConfig & Caveman-systeemprompt
│   ├── avatar_bridge.py     # Client voor Google Colab GPU Avatar Worker (AVATAR_WORKER_URL)
│   ├── tts.py               # Neurale Microsoft edge-tts service (/api/tts & /api/tts/voices)
│   ├── orchestrator.py      # PanelOrchestrator met audio-lock & dual-track providers
│   ├── main.py              # FastAPI-server, /api/providers/status, /api/tts & /ws
│   └── providers/
│       ├── __init__.py
│       ├── base.py
│       ├── mock_provider.py
│       ├── cli_provider.py           # Consumentenspoor: gemini CLI & claude CLI
│       ├── api_provider.py           # Zakelijk spoor: Gemini, Anthropic & OpenAI API
│       ├── openai_compat_provider.py # Universeel spoor: Ollama, DeepSeek, Grok, Azure
│       └── registry.py               # Auto-detectie + lokale opslag (.env & config.local.json)
├── colab/
│   └── avatar_gpu_worker.ipynb
├── frontend/
│   ├── index.html           # Teams v3 video-call interface + Dual-Track Instellingen modal
│   ├── styles.css           # Light & Dark Teams-thema's, 3-tegel & 2x2 grid
│   ├── avatars.js           # Canvas-avatars met Web Audio API lip-sync & Colab stream-slot
│   └── app.js               # WebSocket, neurale TTS speler + AnalyserNode, STT & Opties
├── requirements.txt
├── run.py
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

## Modellen koppelen

Open **Opties** in de onderste Teams-toolbar om per deelnemer de modus te kiezen. Instellingen worden lokaal opgeslagen in `config.local.json` en API-keys in `.env` (beide staan in `.gitignore` en worden nooit naar Git gepusht).

### 1. CLI-modus (Consumentenspoor — zonder losse API-facturatie)
Gebruik je bestaande abonnement via de officiële CLI-tools:
1. Installeer en log eenmalig in op je machine:
   - **Gemini CLI**: installeer `gemini` en voer eenmalig `gemini` uit om in te loggen.
   - **Claude CLI**: installeer `claude` (Claude Code) en log eenmalig in.
2. Open **Opties** in Roundtable — de auto-detectiebalk toont direct `gemini CLI: gevonden` / `claude CLI: gevonden`.
3. Zet de modus van de deelnemer op **Lokale CLI** en klik op **Opslaan**.

### 2. Directe API-modus (Zakelijk spoor)
Vul je sleutel in via **Opties** of plaats ze in een lokaal `.env`-bestand in de projectroot:
```env
GEMINI_API_KEY=AIza...
ANTHROPIC_API_KEY=sk-ant-...
OPENAI_API_KEY=sk-...
```
Zet de deelnemer in **Opties** op **Directe API** en kies het gewenste model (bijv. `gemini-2.5-flash`, `claude-sonnet-4-20250514`, `gpt-4o-mini`).

### 3. OpenAI-compatible modus (Ollama / DeepSeek / Grok / Azure)
Kies **OpenAI-compatible** bij een deelnemer (of activeer **Deelnemer 3**) en vul in:
- **Lokale Ollama**: Base URL `http://localhost:11434/v1`, model bijv. `llama3.2` of `qwen2.5`, API-key leeg laten.
- **DeepSeek**: Base URL `https://api.deepseek.com/v1`, model `deepseek-chat`, met je DeepSeek API-key.
- **Grok (xAI)**: Base URL `https://api.x.ai/v1`, model `grok-2-latest`, met je xAI API-key.
- **Azure OpenAI**: volledige deployment endpoint-URL + je Azure `api-key`.
