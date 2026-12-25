#!/usr/bin/env bash
# Idempotent VPS deploy: pull, keep/migrate SQLite, rebuild compose stack.
set -euo pipefail

APP_DIR="${VPS_PATH:-/opt/shelter-bot}"
COMPOSE_FILE="${COMPOSE_FILE:-compose.yaml}"
cd "${APP_DIR}"

# Never let local edits block the deploy.
git fetch origin production
git reset --hard origin/production

mkdir -p data

# Reuse the existing production DB if the compose volume is still empty.
if [[ ! -f data/shelter_bot.db && -f shelter_bot.db ]]; then
  cp -a shelter_bot.db data/shelter_bot.db
  [[ -f shelter_bot.db-wal ]] && cp -a shelter_bot.db-wal data/shelter_bot.db-wal
  [[ -f shelter_bot.db-shm ]] && cp -a shelter_bot.db-shm data/shelter_bot.db-shm
  echo "[deploy] migrated shelter_bot.db -> data/"
fi

# Old systemd unit must not write to the same DB in parallel.
if systemctl list-unit-files shelter-bot.service >/dev/null 2>&1; then
  systemctl stop shelter-bot || true
  systemctl disable shelter-bot || true
fi

docker compose -f "${COMPOSE_FILE}" build --pull bot api
docker compose -f "${COMPOSE_FILE}" up -d --remove-orphans
docker compose -f "${COMPOSE_FILE}" ps
