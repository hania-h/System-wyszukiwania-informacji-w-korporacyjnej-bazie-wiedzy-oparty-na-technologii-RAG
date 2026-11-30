#!/bin/sh
# Jednorazowe pobranie modeli do Ollamy przy uruchomieniu systemu (usługa "models" w docker-compose.yml).
# Pobiera tylko modele potrzebne przy bieżącej konfiguracji z .env. Modele już pobrane Ollama pomija od razu.
set -e
URL="${OLLAMA_URL:-http://host.docker.internal:11434}"
on() { case "$(echo "$1" | tr '[:upper:]' '[:lower:]' | tr -d ' ')" in true|1|yes) return 0 ;; *) return 1 ;; esac; }

# 1. Czekanie na serwer modeli (kontener Ollamy startuje kilka sekund; Ollama na komputerze musi być włączona)
echo "Serwer modeli: $URL"
i=0
until curl -sf "$URL/api/version" >/dev/null; do
  i=$((i + 1))
  if [ "$i" -ge 60 ]; then
    echo "BŁĄD: serwer modeli nie odpowiada pod $URL. Uruchom Ollamę albo sprawdź OLLAMA_URL w .env." >&2
    exit 1
  fi
  sleep 2
done

# 2. Lista potrzebnych modeli
MODELS="bge-m3"                                                       # model osadzeń (stały, zob. shared/db.py)
[ "$(echo "${LLM_PROVIDER:-ollama}" | tr '[:upper:]' '[:lower:]' | tr -d ' ')" = "ollama" ] && MODELS="$MODELS ${LLM_MODEL:-qwen2.5:7b}"
on "${GENERATE_QUESTIONS:-false}" && MODELS="$MODELS ${QUESTIONS_MODEL:-qwen2.5:3b}"
on "${VISION_SUGGEST:-false}"     && MODELS="$MODELS ${VISION_MODEL:-llava:7b}"

# 3. Pobieranie (żądanie kończy się po pobraniu całego modelu; przy pierwszym uruchomieniu trwa to kilka minut)
for m in $(echo "$MODELS" | tr ' ' '\n' | awk 'NF && !seen[$0]++'); do
  echo "Model $m: pobieranie (jeśli go nie ma)..."
  if ! out=$(curl -sS --fail-with-body -X POST "$URL/api/pull" -H "Content-Type: application/json" \
               -d "{\"model\": \"$m\", \"stream\": false}"); then
    echo "BŁĄD przy pobieraniu $m: $out" >&2
    exit 1
  fi
  echo "Model $m: gotowy"
done
echo "Wszystkie modele są dostępne."
