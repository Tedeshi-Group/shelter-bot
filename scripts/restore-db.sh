#!/usr/bin/env bash
# Restore shelter_bot.db from S3. Stops the bot if asked, restores, optional start.
#
# Usage:
#   restore-db.sh                      # list recent remote backups
#   restore-db.sh <object-name>        # restore that object to DB_PATH
#   restore-db.sh latest               # restore newest remote object
#
# Env: DB_PATH, S3_PATH, RCLONE_BIN, STOP_SERVICE=1, START_SERVICE=1

set -euo pipefail

DB_PATH="${DB_PATH:-/opt/shelter-bot/shelter_bot.db}"
S3_PATH="${S3_PATH:-s3backups:backups/db}"
RCLONE_BIN="${RCLONE_BIN:-rclone}"
STOP_SERVICE="${STOP_SERVICE:-1}"
START_SERVICE="${START_SERVICE:-1}"
WORK_DIR="${BACKUP_WORK_DIR:-/var/tmp/shelter-bot-backup}"
SERVICE_NAME="${SERVICE_NAME:-shelter-bot.service}"

log() {
  echo "[restore-db] $(date -Iseconds) $*"
}

die() {
  echo "[restore-db] ERROR: $*" >&2
  exit 1
}

command -v "${RCLONE_BIN}" >/dev/null || die "rclone not found"

if [[ $# -eq 0 ]]; then
  log "recent objects in ${S3_PATH}:"
  "${RCLONE_BIN}" lsl "${S3_PATH}" --s3-no-check-bucket | sort -k2,3 | tail -n 20
  exit 0
fi

TARGET="$1"
if [[ "${TARGET}" == "latest" ]]; then
  TARGET="$("${RCLONE_BIN}" lsl "${S3_PATH}" --s3-no-check-bucket | sort -k2,3 | tail -n 1 | awk '{print $NF}')"
  [[ -n "${TARGET}" ]] || die "no objects in ${S3_PATH}"
  log "latest = ${TARGET}"
fi

case "${TARGET}" in
  *.db.gz) ;;
  *) die "expected a *.db.gz object name, got: ${TARGET}" ;;
esac

mkdir -p "${WORK_DIR}"
ARCHIVE="${WORK_DIR}/restore-${TARGET}"
RESTORED="${ARCHIVE%.gz}"

cleanup() {
  rm -f "${ARCHIVE}" "${RESTORED}"
}
trap cleanup EXIT

log "download ${S3_PATH}/${TARGET}"
"${RCLONE_BIN}" copyto "${S3_PATH}/${TARGET}" "${ARCHIVE}" --s3-no-check-bucket

log "decompress"
gunzip -c "${ARCHIVE}" > "${RESTORED}"
[[ -s "${RESTORED}" ]] || die "restored file is empty"

if [[ "${STOP_SERVICE}" == "1" ]] && command -v systemctl >/dev/null; then
  log "stop ${SERVICE_NAME}"
  sudo systemctl stop "${SERVICE_NAME}"
fi

if [[ -f "${DB_PATH}" ]]; then
  PREV="${DB_PATH}.before-restore-$(date +%Y%m%d_%H%M%S)"
  log "keep current db as ${PREV}"
  mv "${DB_PATH}" "${PREV}"
fi

log "install ${RESTORED} -> ${DB_PATH}"
cp "${RESTORED}" "${DB_PATH}"
if id bot >/dev/null 2>&1; then
  chown bot:bot "${DB_PATH}" 2>/dev/null || true
fi
chmod 644 "${DB_PATH}" 2>/dev/null || true

if [[ "${START_SERVICE}" == "1" ]] && command -v systemctl >/dev/null; then
  log "start ${SERVICE_NAME}"
  sudo systemctl start "${SERVICE_NAME}"
fi

log "done. verify with: alembic current && journalctl -u ${SERVICE_NAME} -n 50"
