#!/bin/sh
# Har kecha 02:30 Toshkent vaqti (= 21:30 UTC) da pg_dump; 30 kundan eskilari o'chiriladi.
set -e
while true; do
  now=$(date -u +%s)
  target=$(date -u -d "$(date -u +%Y-%m-%d) 21:30:00" +%s)
  [ "$target" -le "$now" ] && target=$((target + 86400))
  sleep $((target - now))
  f="/backups/chorkesar_$(date -u +%Y%m%d).sql.gz"
  if pg_dump -h db -U chorkesar chorkesar | gzip > "$f.tmp"; then mv "$f.tmp" "$f"; echo "zaxira: $f"; else rm -f "$f.tmp"; echo "XATO: zaxira olinmadi"; fi
  find /backups -name 'chorkesar_*.sql.gz' -mtime +30 -delete
done
