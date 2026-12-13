#!/bin/zsh
# Dubbelklik om Roundtable te starten (opent automatisch http://127.0.0.1:8000 in je browser).
# Stopt eerst een eerder gestarte Roundtable-server, installeert ontbrekende pakketten en start opnieuw.

PROJECT_DIR="${ROUNDTABLE_DIR:-$(cd "$(dirname "$0")" && pwd)}"
cd "$PROJECT_DIR" || { echo "Projectmap niet gevonden: $PROJECT_DIR"; read -k1; exit 1; }

echo "Roundtable wordt gestart vanuit: $PROJECT_DIR"

# 1) Oude Roundtable-server op poort 8000 stoppen (alleen processen die run.py draaien).
for pid in $(lsof -ti tcp:8000 -sTCP:LISTEN 2>/dev/null); do
  if ps -o command= -p "$pid" | grep -q "run.py"; then
    echo "Oude Roundtable-server (pid $pid) wordt gestopt..."
    kill "$pid" 2>/dev/null
    sleep 1
  fi
done

# 2) Virtualenv + pakketten (alleen opnieuw installeren als requirements.txt veranderde).
if [ ! -x .venv/bin/python ]; then
  echo "Virtualenv aanmaken..."
  python3 -m venv .venv || { echo "Kon geen virtualenv maken."; read -k1; exit 1; }
fi
REQ_HASH="$(shasum requirements.txt | cut -d' ' -f1)"
if [ "$(cat .venv/.requirements.sha 2>/dev/null)" != "$REQ_HASH" ]; then
  echo "Pakketten installeren/bijwerken..."
  .venv/bin/python -m pip install -q -r requirements.txt && echo "$REQ_HASH" > .venv/.requirements.sha
fi

# 3) Kokoro-82M stemmodel (eenmalig ~350 MB, lokaal, gratis).
mkdir -p models/kokoro
for f in kokoro-v1.0.onnx voices-v1.0.bin; do
  if [ ! -s "models/kokoro/$f" ]; then
    echo "Kokoro-stemmodel downloaden: $f ..."
    curl -fL --progress-bar -o "models/kokoro/$f.part" \
      "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/$f" \
      && mv "models/kokoro/$f.part" "models/kokoro/$f"
  fi
done

# 4) Waarschuwen als de gratis Gemini-key ontbreekt (stemmen vallen dan terug op edge-tts).
if ! grep -qE '^GEMINI_API_KEY=.+' .env 2>/dev/null; then
  echo ""
  echo "Let op: geen GEMINI_API_KEY in .env. Maak er gratis een aan op https://aistudio.google.com/apikey"
  echo ""
fi

# 5) Starten (opent de browser vanzelf). Venster sluiten of Ctrl+C = server stoppen.
exec .venv/bin/python run.py
