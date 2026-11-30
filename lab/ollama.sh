#!/usr/bin/env bash
# Run an open-weight model for LLM_PROVIDER=local.
#   make ollama-up MODEL=qwen2.5:1.5b   (lab/ollama.sh up <model>)
#   make ollama-down                    (lab/ollama.sh down)
# macOS and Windows run Ollama natively so it can use the GPU (Docker Desktop can't use Apple's GPU).
# Linux, Codespaces and CI use the ollama service in docker-compose.yml.
set -euo pipefail
cd "$(dirname "$0")/.."
USAGE="usage: make ollama-up MODEL=<model from ollama.com/library, e.g. qwen2.5:1.5b> | make ollama-down"
mkdir -p .lab

if [ "${1:-}" = down ]; then
  case "$(uname -s)" in
    Darwin) brew services stop ollama ;;
    # the tray app restarts the server, so stop both
    MINGW* | MSYS* | CYGWIN*) taskkill //F //IM "ollama app.exe" //IM ollama.exe >/dev/null 2>&1 || true ;;
    *) docker compose --profile local-llm stop ollama ;;
  esac
  echo "ollama stopped"
  exit 0
fi
[ "${1:-}" = up ] || { echo "$USAGE" >&2; exit 2; }
MODEL=${2:?$USAGE}

native() {
  # the container would hold port 11434
  docker compose --profile local-llm stop ollama >/dev/null 2>&1 || true
  URL=http://host.docker.internal:11434/v1
}

case "$(uname -s)" in
  Darwin)
    native
    command -v ollama >/dev/null || brew install --yes ollama
    # the traffic bot sends ~2.5 req/s; one request at a time can't keep up. launchd services read launchctl env
    if [ "$(launchctl getenv OLLAMA_NUM_PARALLEL)" != 4 ]; then
      launchctl setenv OLLAMA_NUM_PARALLEL 4
      brew services restart ollama
    elif ! curl -sf localhost:11434 >/dev/null; then
      brew services start ollama
    fi
    OLLAMA=ollama ;;
  MINGW* | MSYS* | CYGWIN*)
    native
    # winget doesn't refresh PATH for this shell, so fall back to the install location
    command -v ollama >/dev/null || [ -x "$LOCALAPPDATA/Programs/Ollama/ollama.exe" ] ||
      winget install -e --id Ollama.Ollama --accept-source-agreements --accept-package-agreements
    OLLAMA=$(command -v ollama || echo "$LOCALAPPDATA/Programs/Ollama/ollama.exe")
    curl -sf localhost:11434 >/dev/null || (nohup "$OLLAMA" serve >.lab/ollama.log 2>&1 &) ;;
  *)
    docker compose --profile local-llm up -d ollama
    URL=http://ollama:11434/v1
    OLLAMA="docker compose exec -T ollama ollama" ;;
esac

for _ in $(seq 60); do curl -sf localhost:11434 >/dev/null && break; sleep 1; done
curl -sf localhost:11434 >/dev/null || { echo "ollama did not start on localhost:11434" >&2; exit 1; }
$OLLAMA pull "$MODEL"

cat <<EOF

Ollama is serving $MODEL. Put these in .env, then restart the slot (./lab/stack slot start blue --ref HEAD):
  LLM_PROVIDER=local
  LLM_MODEL=$MODEL
  OLLAMA_URL=$URL
EOF
