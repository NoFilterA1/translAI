#!/bin/bash
cd "$(dirname "$0")"

# Start Ollama if not running
if ! curl -s http://localhost:11434/api/tags > /dev/null 2>&1; then
  echo "Запускаю Ollama..."
  ollama serve &
  sleep 2
fi

# Activate venv and start server
source .venv/bin/activate
uvicorn app:app --host 0.0.0.0 --port 7860 --reload
