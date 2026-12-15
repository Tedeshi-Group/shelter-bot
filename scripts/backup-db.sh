#!/usr/bin/env bash
# Consistent SQLite snapshot → gzip → S3 (rclone) + Discord notify.
# Secrets and paths come from the environment (systemd EnvironmentFile=.env).

set -euo pipefail

DB_PATH="${DB_PATH:-/opt/shelter-bot/shelter_bot.db}"
WORK_DIR="${BACKUP_WORK_DIR:-/var/tmp/shelter-bot-backup}"
S3_PATH="${S3_PATH:-s3backups:backups/db}"
RETENTION_DAYS="${RETENTION_DAYS:-30}"
DISCORD_WEBHOOK="${DISCORD_BACKUP_WEBHOOK:-}"
SQLITE_BIN="${SQLITE_BIN:-sqlite3}"
RCLONE_BIN="${RCLONE_BIN:-rclone}"
PYTHON_BIN="${PYTHON_BIN:-python3}"

DATE_TAG="$(date +%Y-%m-%d_%H%M%S)"
SNAPSHOT="${WORK_DIR}/shelter_bot-${DATE_TAG}.db"
ARCHIVE="${SNAPSHOT}.gz"
OBJECT_NAME="shelter_bot-${DATE_TAG}.db.gz"
LOG_PREFIX="[backup-db]"

log() {
  echo "${LOG_PREFIX} $(date -Iseconds) $*"
}

notify() {
  local text="$1"
  if [[ -z "${DISCORD_WEBHOOK}" ]]; then
    log "discord webhook not set, skip notify"
    return 0
  fi
  "${PYTHON_BIN}" - "$DISCORD_WEBHOOK" "$text" <<'PY' || log "warn: discord notify failed"
import json, sys, urllib.request

webhook, text = sys.argv[1], sys.argv[2]
req = urllib.request.Request(
    webhook,
    data=json.dumps({"content": text}).encode("utf-8"),
    headers={"Content-Type": "application/json"},
    method="POST",
)
urllib.request.urlopen(req, timeout=15).read()
PY
}

fail() {
  local msg="$1"
  log "ERROR: ${msg}"
  notify "shelter-bot backup FAILED: ${msg}"
  exit 1
}

cleanup() {
  rm -f "${SNAPSHOT}" "${ARCHIVE}" 2>/dev/null || true
}

trap cleanup EXIT
trap 'fail "unexpected error on line $LINENO"' ERR

[[ -f "${DB_PATH}" ]] || fail "database not found: ${DB_PATH}"
command -v "${SQLITE_BIN}" >/dev/null || fail "sqlite3 not found"
command -v "${RCLONE_BIN}" >/dev/null || fail "rclone not found"

mkdir -p "${WORK_DIR}"
chmod 700 "${WORK_DIR}" 2>/dev/null || true

log "snapshot ${DB_PATH} -> ${SNAPSHOT}"
# Online-safe backup (works under WAL / concurrent writes). Never cp a live .db.
"${SQLITE_BIN}" "${DB_PATH}" ".backup '${SNAPSHOT}'"
[[ -s "${SNAPSHOT}" ]] || fail "snapshot is empty"

log "compress -> ${ARCHIVE}"
gzip -9 -c "${SNAPSHOT}" > "${ARCHIVE}"
rm -f "${SNAPSHOT}"

SIZE="$(wc -c < "${ARCHIVE}" | tr -d ' ')"
log "upload ${ARCHIVE} (${SIZE} bytes) -> ${S3_PATH}/${OBJECT_NAME}"
"${RCLONE_BIN}" copyto "${ARCHIVE}" "${S3_PATH}/${OBJECT_NAME}" \
  --s3-no-check-bucket \
  --retries 3 \
  --low-level-retries 10

log "prune remote older than ${RETENTION_DAYS}d in ${S3_PATH}"
"${RCLONE_BIN}" delete "${S3_PATH}" \
  --min-age "${RETENTION_DAYS}d" \
  --s3-no-check-bucket \
  --retries 3 || log "warn: prune failed (non-fatal)"

log "done"
notify "shelter-bot backup OK: \`${OBJECT_NAME}\` (${SIZE} bytes) → ${S3_PATH}, retention ${RETENTION_DAYS}d"
