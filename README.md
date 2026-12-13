# Roundtable

A local, Teams-style multi-agent video call. Talk live (webcam + mic) with AI panelists who take strict turns, think and speak in ~1 second, and never talk over each other.

---

Lokale **Microsoft Teams-stijl video-call** waarin jij (echte webcam & microfoon) live discussieert met AI-panelleden, standaard met de personages **Jason en Lucia** (Vice City-scenario). Ze hebben strikte beurtverdeling, Auto-Flow en Barge-in.

## Wat is er nieuw in v5 (live & snel)

| | v4 (oud) | v5 (nu) |
|---|---|---|
| Reactietijd na jouw zin | 25–50 s | **~1–1,5 s tot het eerste geluid** |
| Denken + stem | `claude` CLI (geen streaming) → edge-tts MP3 → Colab Wav2Lip → download | **Gemini Live**: denkt én spreekt in één streaming-verbinding |
| Stemmen | beleefde edge-tts nieuwslezers | **karakterstemmen met regie** (accent, leeftijd, tempo, houding), te kiezen en te beluisteren in Opties |
| Avatar | Wav2Lip 96×96 + kunstmatig `cv2.remap`-knipperen | **video-loops** (idle/praten) die op het ritme van de echte stem wisselen; zonder loops beweegt het portret subtiel mee |
| Kosten | gratis Colab | **€0**: alleen een gratis Gemini-key (AI Studio, gratis tier, geen facturering) |

De oude Colab-route blijft beschikbaar als **Avatar-engine: Colab (legacy)**.

## Starten (zonder terminal)

1. Maak gratis een Gemini-key aan op <https://aistudio.google.com/apikey> (geen betaalgegevens nodig).
2. Zet hem in `.env` in de projectmap: `GEMINI_API_KEY=AIza...` (`.env` staat in `.gitignore`).
3. **Dubbelklik op `Start Roundtable.command`** (of de snelkoppeling op je bureaublad). Het script stopt een oude Roundtable-server, installeert ontbrekende pakketten en opent `http://127.0.0.1:8000`.

Handmatig kan ook:

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python run.py
```

## Hoe een beurt verloopt

```
jouw stem (Web Speech, 1,1 s stilte) ─► backend-orchestrator (strikte beurten, naamherkenning)
   └─► Gemini Live (WebSocket): persona + stemregie + gedeelde tijdlijn
         ├─ audio (PCM 24 kHz) ─► browser WebAudio, naadloos gepland ─► spreekring + avatar-loop
         └─ transcriptie       ─► ondertitels + chat-transcript
   browser meldt `speech_done` zodra het laatste blok is uitgespeeld ─► volgende spreker
```

Automatische terugval als Gemini Live faalt: **tekstmodel** (Gemini API gestreamd, of je lokale `claude` CLI met Haiku) → eerste zin meteen naar **Gemini TTS**. Is dat niet beschikbaar, dan gaat het naar **edge-tts**. Als laatste vangnet is er de **simulatie**.

> Let op: de gewone Gemini TTS-modellen staan op de gratis tier maar ongeveer **10 verzoeken per dag per model** toe. Daarom is Gemini Live (zonder die daglimiet) de standaard.

## Stemmen kiezen

**Opties → Live stem & avatar**: kies per personage een van de Gemini-stemmen en pas de regie aan, bijvoorbeeld *"rough, gravelly Southern drawl, laid-back"*. Met **▶ Beluister** hoor je meteen een proefzin. Klik daarna op **Opslaan**.

De stemmen zijn bewust **geïnspireerd op** de personages en geen klonen van echte stemacteurs.

## Levende avatars (video-loops, optioneel)

Per personage twee korte video's, gemaakt vanuit het portret, bijvoorbeeld met **Veo in de Gemini-app** of Flow (Google AI Ultra/Pro):

| Bestand | Prompt-idee (upload het portret als startbeeld) |
|---|---|
| idle | *"Animate this exact photo as a live webcam feed. The person sits still, listens, breathes naturally and blinks occasionally, with tiny natural head movements. Mouth closed, no talking. Static camera, same framing and lighting, no camera movement."* |
| talk | *"Animate this exact photo as a live webcam feed. The person talks casually to the camera on a video call with natural mouth movement, small nods and expressions. Static camera, same framing and lighting, no camera movement."* |

Daarna (audio wordt verwijderd, het einde vloeit naadloos over in het begin):

```bash
.venv/bin/python tools/prepare_avatar_loops.py jason idle ~/Downloads/jason_idle.mp4
.venv/bin/python tools/prepare_avatar_loops.py jason talk ~/Downloads/jason_talk.mp4
.venv/bin/python tools/prepare_avatar_loops.py lucia idle ~/Downloads/lucia_idle.mp4
.venv/bin/python tools/prepare_avatar_loops.py lucia talk ~/Downloads/lucia_talk.mp4
```

Dit schrijft `frontend/assets/avatars/{gemini,claude}_{idle,talk}.mp4`. Tijdens het spreken toont de tegel de praat-loop zodra er stem is, en valt ze in pauzes terug naar idle. Zonder loops zie je het portret met een subtiele hoofdbeweging, spreekring en audio-visualizer.

## Modellen koppelen

Per deelnemer in **Opties**:
- **Gratis Gemini API**: tekstmodel als terugval (standaard `gemini-3.5-flash-lite`, eerste woord in ~0,5 s).
- **Lokale CLI**: je ingelogde `claude` CLI. Die draait automatisch Haiku, met streaming, zonder MCP/plugins en met stdin gesloten (~1–1,5 s tot het eerste woord).
- **Directe API (Anthropic)** of **OpenAI-compatible (Ollama / DeepSeek / ...)**.

Alle lokale instellingen (`config.local.json`) en sleutels (`.env`) staan in `.gitignore` en worden nooit gecommit.

## Legacy: Colab Wav2Lip GPU-worker

[`colab/avatar_gpu_worker.ipynb`](colab/avatar_gpu_worker.ipynb) werkt nog steeds. Zet in Opties de **Avatar-engine** op *Colab Wav2Lip (legacy)* en vul de tunnel-URL in. Reken wel op 20 s of meer per beurt.
