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

Andere stem-engines (Opties → Stem-engine): **Kokoro-82M** (lokaal op je Mac, onbeperkt, Amerikaans Engels, per personage een stem + tempo, bv. `am_onyx` @ 0.88 voor Jason en `af_bella` @ 1.03 voor Lucia), Gemini TTS of edge-tts.

Automatische terugval als Gemini Live faalt: **tekstmodel** (Gemini API gestreamd, of je lokale `claude` CLI met Haiku) → eerste zin meteen naar **Gemini TTS**. Is dat niet beschikbaar, dan gaat het naar **edge-tts**. Als laatste vangnet is er de **simulatie**.

> Let op: de gewone Gemini TTS-modellen staan op de gratis tier maar ongeveer **10 verzoeken per dag per model** toe. Daarom is Gemini Live (zonder die daglimiet) de standaard.

## Director Mode (voor je opname)

Knop **Director** in de toolbar:
1. Schrijf een kort script, één regel per beurt: `YOU: ...`, `JASON: ...`, `LUCIA: ...`. Een voorbeeld staat al klaar.
2. Klik op **Render clips**. Per AI-regel wordt de exacte tekst ingesproken (Gemini TTS, met Kokoro als terugval) en een video gemaakt:
   - **met de Colab-worker** ([`colab/director_lipsync_worker.ipynb`](colab/director_lipsync_worker.ipynb), LatentSync 1.5 op een gratis T4): **echte lip-sync** bovenop de praat-loop (Veo) of het portret;
   - zonder worker: lokaal de praat-loop met de stem eronder.
3. **Start opname**: bovenaan verschijnt een autocue met jouw volgende regel. Zeg hem live (microfoon) of druk op **Enter / →**. De reactie van Jason/Lucia start direct (<0,3s), want alles staat al in je browser. **Spatie** stopt de huidige clip, **Esc** sluit Director Mode af.

Clips worden lokaal bewaard in `director_cache/` (niet in Git). Opnieuw renderen slaat regels over die niet veranderd zijn.

### Colab-worker starten

Open het notebook in Colab via <https://colab.research.google.com/github/djrien-ai/roundtable/blob/main/colab/director_lipsync_worker.ipynb>, kies **T4 GPU** en doe **Runtime → Run all**. Plak de geprinte `https://….trycloudflare.com` URL bij **Opties → AVATAR_WORKER_URL** en sla op. De Avatar-engine mag op **Live** blijven staan: Director Mode gebruikt de worker automatisch.

## Stemmen kiezen

**Opties → Live stem & avatar**: kies per personage een van de Gemini-stemmen en pas de regie aan, bijvoorbeeld *"rough, gravelly Southern drawl, laid-back"*. Met **▶ Beluister** hoor je meteen een proefzin. Klik daarna op **Opslaan**.

De stemmen zijn bewust **geïnspireerd op** de personages en geen klonen van echte stemacteurs.

## Levende gezichten: viseme-engine (standaard)

Per personage 16 beelden van exact hetzelfde portret, waarin alleen de mond of de ogen anders staan (`frontend/assets/avatars/visemes/<jason|lucia>/01_rest.png … 16_brows_up.png`): 13 mondstanden (m/b/p, f/v, th, l, aa, uh, ee, eh, oh, oo, s, r) plus half dicht, dicht en opgetrokken wenkbrauwen.

```bash
.venv/bin/python tools/build_viseme_atlas.py
```

Dit knipt automatisch alleen de mond- en oogzone uit (met een zachte rand) en schrijft een lichte atlas (`atlas/manifest.json`, ±300 KB per personage). In de browser:
- **mond:** ~12 keer per seconde wordt een mondstand gekozen op basis van de echte stem: luidheid met automatische volumeregeling, plus de verhouding tussen lage, middelste en hoge frequenties (rond/open/breed/sisklank). Tussen twee standen zit een korte overvloeiing;
- **ogen:** knipperen met echte gesloten ogen op een natuurlijk willekeurig ritme, af en toe een dubbele knipper, en bij nadruk soms opgetrokken wenkbrauwen;
- **hoofd:** ademende beweging en lichte beweging op de stem.

Werkt in Live Mode en in Director Mode, zonder vertraging en volledig lokaal. Zijn er viseme-beelden, dan hebben die voorrang op video-loops.

## Levende avatars met video-loops (alternatief)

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

[`colab/avatar_gpu_worker.ipynb`](colab/avatar_gpu_worker.ipynb) (Wav2Lip, live per beurt) werkt nog steeds. Zet in Opties de **Avatar-engine** op *Colab Wav2Lip (legacy)* en vul de tunnel-URL in. Reken wel op 20 s of meer per beurt.
