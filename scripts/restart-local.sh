#!/bin/bash
if [ -f "$(dirname "$0")/../data/KOCHIRILDI" ] && [ "${MAJBURIY:-}" != "1" ]; then
  echo "Agent serverga ko'chirilgan - noutbukda yoqilmaydi (bitta Telegram akkaunt ikki joyda ishlamasin)."
  echo "Baribir yoqish kerak bo'lsa: MAJBURIY=1 $0"
  exit 1
fi
# Lokal serverni xavfsiz qayta ishga tushirish: eski nusxa to'liq to'xtaguncha kutiladi
# (bitta Telegram sessiyasidan ikki dastur foydalansa, Telegram sessiyani bekor qilishi mumkin).
cd "$(dirname "$0")/../backend"
pkill -TERM -f "[m] app[.]main"
for i in $(seq 1 20); do pgrep -f "[m] app[.]main" >/dev/null || break; sleep 0.5; done
pkill -KILL -f "[m] app[.]main" 2>/dev/null; sleep 0.5
if pgrep -f "[m] app[.]main" >/dev/null; then echo "Eski server to'xtamadi"; exit 1; fi
# lokal PostgreSQL (kompyuter qayta yoqilganda to'xtab qoladi) - kerak bo'lsa yoqiladi
../.venv/bin/python -m app.devdb >/dev/null || { echo "Baza ishga tushmadi"; exit 1; }
nohup ../.venv/bin/python -m app.main >> ../data/server.log 2>&1 &
for i in $(seq 1 40); do curl -sf localhost:8080/healthz >/dev/null && break; sleep 0.5; done
echo "Server ishga tushdi (PID $(pgrep -f '[m] app[.]main'))"
