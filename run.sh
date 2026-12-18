#!/usr/bin/env bash
set -euo pipefail

# Always run from the directory containing this script
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

echo "============================================================"
echo "  Offenso QuizPulse - Production Docker Launcher"
echo "============================================================"

# Verify Docker CLI is installed
if ! command -v docker >/dev/null 2>&1; then
    echo "[ERROR] Docker is not installed. Please install Docker first."
    exit 1
fi

# Verify Docker daemon is running and accessible
if ! docker info >/dev/null 2>&1; then
    echo "[ERROR] Docker daemon is not running or you lack permission to access it."
    echo "        Try: sudo systemctl start docker"
    echo "        Or add your user to the docker group: sudo usermod -aG docker \$USER"
    exit 1
fi

# Support both Docker Compose v2 ('docker compose') and v1 ('docker-compose')
if docker compose version >/dev/null 2>&1; then
    COMPOSE_CMD=(docker compose)
elif command -v docker-compose >/dev/null 2>&1; then
    COMPOSE_CMD=(docker-compose)
else
    echo "[ERROR] Docker Compose is not installed."
    exit 1
fi

# Generate alphanumeric random strings safely under pipefail (no SIGPIPE)
gen_secret() {
    local length="$1"
    local out=""
    while [[ "${#out}" -lt "$length" ]]; do
        out+="$(LC_ALL=C head -c 512 /dev/urandom | LC_ALL=C tr -dc 'A-Za-z0-9')"
    done
    printf '%s' "${out:0:$length}"
}

if [[ ! -f ".env" ]]; then
    if [[ ! -f ".env.example" ]]; then
        echo "[ERROR] .env.example not found. Cannot generate .env."
        exit 1
    fi
    echo "[INFO] Creating .env from .env.example with generated secrets..."
    SECRET_KEY="$(gen_secret 56)"
    PG_PASS="$(gen_secret 24)"
    sed \
        -e "s|replace-with-a-long-random-50-plus-char-secret-key|${SECRET_KEY}|g" \
        -e "s|replace-with-strong-postgres-password|${PG_PASS}|g" \
        .env.example > .env
    chmod 600 .env
fi

echo "[INFO] Building and starting all services via Docker Compose..."
if ! "${COMPOSE_CMD[@]}" up -d --build; then
    echo "[ERROR] Failed to start Docker Compose services."
    exit 1
fi

echo ""
echo "[SUCCESS] Offenso QuizPulse is running!"
echo "  - App URL:        http://localhost"
echo "  - Health Check:   http://localhost/health/"
echo "  - Admin Studio:   http://localhost/analytics/admin/"
echo "  - Django Admin:   http://localhost/admin/"
echo ""
echo "  Check .env for configured account/environment settings."
echo "  To view logs:     ${COMPOSE_CMD[*]} logs -f"
echo "  To stop:          ${COMPOSE_CMD[*]} down"
echo "============================================================"
