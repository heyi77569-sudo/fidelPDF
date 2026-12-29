#!/usr/bin/env bash
# ==============================================================================
# FidelPDF PostgreSQL Daily Logical Backup & Offsite Sync
# Usage (cron daily at 03:15 UTC):
#   15 3 * * * /opt/fidelpdf/scripts/backup_pg.sh >> /var/log/fidelpdf_backup.log 2>&1
# ==============================================================================
set -euo pipefail

BACKUP_DIR="${FIDELPDF_BACKUP_DIR:-/var/backups/fidelpdf}"
RETENTION_DAYS="${FIDELPDF_BACKUP_RETENTION_DAYS:-14}"
PG_CONTAINER="${FIDELPDF_PG_CONTAINER:-fidelpdf-postgres}"
PG_USER="${POSTGRES_USER:-fidelpdf}"
PG_DB="${POSTGRES_DB:-fidelpdf}"
OFFSITE_DEST="${FIDELPDF_BACKUP_OFFSITE_URI:-}"  # e.g. s3://my-bucket/pg-backups or r2:fidelpdf-backups

mkdir -p "${BACKUP_DIR}"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
TARGET_FILE="${BACKUP_DIR}/${PG_DB}_${STAMP}.dump"
TMP_FILE="${TARGET_FILE}.tmp"

echo "[backup_pg] $(date -u +%FT%TZ) starting pg_dump for ${PG_DB} -> ${TARGET_FILE}"

if [ -n "${DATABASE_URL_SYNC:-}" ]; then
    pg_dump -Fc -Z 6 --no-owner --no-acl "${DATABASE_URL_SYNC}" -f "${TMP_FILE}"
else
    docker exec "${PG_CONTAINER}" pg_dump -U "${PG_USER}" -d "${PG_DB}" -Fc -Z 6 --no-owner --no-acl > "${TMP_FILE}"
fi

# Verify archive integrity before promoting temp file
if [ ! -s "${TMP_FILE}" ]; then
    rm -f "${TMP_FILE}"
    echo "[backup_pg] ERROR: dump output is empty" >&2
    exit 1
fi
mv -f "${TMP_FILE}" "${TARGET_FILE}"
chmod 600 "${TARGET_FILE}"

SIZE_BYTES="$(wc -c < "${TARGET_FILE}")"
echo "[backup_pg] $(date -u +%FT%TZ) verified backup ${TARGET_FILE} (${SIZE_BYTES} bytes)"

# Optional offsite upload (supports rclone or AWS CLI for S3/R2)
if [ -n "${OFFSITE_DEST}" ]; then
    if command -v rclone >/dev/null 2>&1 && [[ "${OFFSITE_DEST}" != s3://* ]]; then
        rclone copyto "${TARGET_FILE}" "${OFFSITE_DEST}/$(basename "${TARGET_FILE}")"
        echo "[backup_pg] uploaded via rclone to ${OFFSITE_DEST}"
    elif command -v aws >/dev/null 2>&1; then
        aws s3 cp "${TARGET_FILE}" "${OFFSITE_DEST}/$(basename "${TARGET_FILE}")"
        echo "[backup_pg] uploaded via aws s3 to ${OFFSITE_DEST}"
    else
        echo "[backup_pg] WARNING: FIDELPDF_BACKUP_OFFSITE_URI set but neither rclone nor aws CLI found" >&2
    fi
fi

# Prune local backups older than RETENTION_DAYS
find "${BACKUP_DIR}" -maxdepth 1 -type f -name "${PG_DB}_*.dump" -mtime "+${RETENTION_DAYS}" -delete
echo "[backup_pg] $(date -u +%FT%TZ) retention pruning complete (>${RETENTION_DAYS}d removed)"
