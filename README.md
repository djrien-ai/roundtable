# Roundtable

A local, Teams-style multi-agent discussion panel. Orchestrate structured, concise roundtables between you, Gemini, Claude, and other LLMs—without agents talking over each other.

---

Lokaal gestructureerd AI-discussiepanel met een **Python FastAPI + WebSocket** backend en een donkere, op **Microsoft Teams** geïnspireerde webinterface.

Jij bent de menselijke gespreksleider. De centrale `PanelOrchestrator` beheert de gedeelde gesprekstijdlijn, voorkomt dat AI-agents door elkaar praten en dwingt strikte **Caveman-regels** af (geen begroetingen, geen beleefdheidsfranje, direct ter zake, maximaal 3–4 zinnen per beurt).

## Mappenstructuur

```text
ai-discussion-panel/
├── backend/
│   ├── __init__.py
│   ├── main.py          # FastAPI-server, static hosting & WebSocket (/ws)
│   └── orchestrator.py  # PanelOrchestrator, gedeelde tijdlijn, Caveman-prompt & providers
├── frontend/
│   ├── index.html       # Teams-stijl webinterface
│   ├── styles.css       # Donkere vormgeving + actieve-spreker animaties
│   └── app.js           # WebSocket-client & moderator-bediening
├── requirements.txt     # Python-afhankelijkheden
├── run.py               # Startscript (start server + opent browser)
└── README.md
```

## Lokaal starten

1. Ga naar de projectmap:
   ```bash
   cd "ai-discussion-panel"
   ```
2. Maak (eenmalig) een virtuele omgeving aan en activeer deze:
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   ```
3. Installeer de afhankelijkheden:
   ```bash
   pip install -r requirements.txt
   ```
4. Start het panel:
   ```bash
   python run.py
   ```
   De server start standaard op `http://127.0.0.1:8000` en opent automatisch in je browser.

### Handige startopties

- Andere poort kiezen: `python run.py --port 8080`
- Zonder browser automatisch openen: `python run.py --no-browser`
- Auto-reload tijdens ontwikkelen: `python run.py --reload`

## Simulatiemodus vs. echte LLM-providers (v2)

Zonder geconfigureerde API-keys of OAuth-tokens draait `PanelOrchestrator` automatisch in de **ingebouwde simulatiemodus** (`MockLLMProvider`). Gemini (analytisch/architectuur) en Claude (kritisch/nuance) lezen de volledige gedeelde tijdlijn en reageren direct op jouw bericht en op elkaars eerdere antwoorden.

Voor een latere overstap naar live modellen zijn `GeminiProvider` en `ClaudeProvider` al voorbereid in `backend/orchestrator.py`:
- Installeer de gewenste SDK (`google-genai` en/of `anthropic`).
- Stel `GEMINI_API_KEY` (of `GEMINI_OAUTH_TOKEN`) en/of `ANTHROPIC_API_KEY` (of `CLAUDE_OAUTH_TOKEN`) in als environment-variabele.
- Herstart `python run.py`; de UI schakelt automatisch over naar **Live** per geconfigureerde provider.
