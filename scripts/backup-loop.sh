#!/bin/sh
# Database backups for the "backup" compose service (postgres:17-alpine, busybox sh).
#   (no args)  loop: back up now if the newest backup is older than 24 h (or none), then every 24 h
#   --once     one backup now, then exit (used by scripts/backup)
# Files: /backups/kotone-itsm-YYYYmmdd-HHMM.sql.gz (UTC), mode 600; the newest 30 are kept. Backups made before the
# rename (inventory-*.sql.gz) are left alone: retention never deletes them.
# /backups/backup.log gets one status line per run: time, file, size, ok/failed. Never any data.
# Connection settings come from PGHOST/PGUSER/PGDATABASE/PGPASSWORD (docker-compose.yml).
set -u
set -o pipefail
umask 077

DIR=${BACKUP_DIR:-/backups}
KEEP=30
DAY=86400
LOG="$DIR/backup.log"

mkdir -p "$DIR"
chmod 700 "$DIR"

newest() { ls -1 "$DIR"/kotone-itsm-*.sql.gz 2>/dev/null | sort | tail -n 1; }

backup_once() {
    name="kotone-itsm-$(date -u +%Y%m%d-%H%M).sql.gz"
    tmp="$DIR/.$name.partial"
    if pg_dump --no-owner --clean --if-exists | gzip -c > "$tmp" && [ -s "$tmp" ]; then
        mv -f "$tmp" "$DIR/$name"
        chmod 600 "$DIR/$name"
        size=$(wc -c < "$DIR/$name" | tr -d ' ')
        echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) $name $size bytes ok" >> "$LOG"
        # Retention: keep the newest $KEEP backup files, delete older ones.
        ls -1 "$DIR"/kotone-itsm-*.sql.gz 2>/dev/null | sort -r | tail -n +$((KEEP + 1)) | while read -r old; do
            rm -f "$old"
        done
        echo "$DIR/$name"
        return 0
    fi
    rm -f "$tmp"
    echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) $name 0 bytes failed" >> "$LOG"
    echo "backup failed (see backups/backup.log)" >&2
    return 1
}

chmod 600 "$LOG" 2>/dev/null || true

if [ "${1:-}" = "--once" ]; then
    backup_once
    exit $?
fi

# Loop. Check hourly and back up once the newest backup is 24 h old; this also catches up
# after the PC slept or the stack was stopped. A failed backup is retried at the next check.
while true; do
    last=$(newest)
    if [ -z "$last" ]; then
        age=$DAY
    else
        age=$(( $(date +%s) - $(stat -c %Y "$last") ))
    fi
    if [ "$age" -ge "$DAY" ]; then
        backup_once > /dev/null || true
    fi
    sleep 3600
done
