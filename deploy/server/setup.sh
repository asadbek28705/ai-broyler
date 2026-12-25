#!/bin/bash
# Serverda bir marta ishga tushiriladi (root): paketlar, foydalanuvchi, PostgreSQL, Python 3.12, kutubxonalar.
set -euo pipefail
APP=/opt/chorkesar-agent
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -y -q postgresql ffmpeg build-essential curl ca-certificates certbot python3-certbot-nginx
id agent >/dev/null 2>&1 || useradd --system --home "$APP" --shell /usr/sbin/nologin agent
mkdir -p "$APP/data" && chown -R agent:agent "$APP"

# PostgreSQL: baza va foydalanuvchi (parol .env da)
PGPASS=$(grep -oP '(?<=postgresql\+asyncpg://agent:)[^@]+' "$APP/.env")
sudo -u postgres psql -tc "SELECT 1 FROM pg_roles WHERE rolname='agent'" | grep -q 1 || \
  sudo -u postgres psql -c "CREATE ROLE agent LOGIN PASSWORD '$PGPASS'"
sudo -u postgres psql -tc "SELECT 1 FROM pg_database WHERE datname='agent'" | grep -q 1 || \
  sudo -u postgres createdb -O agent agent

# Python 3.12 (uv orqali - tizim python versiyasidan qat'i nazar)
command -v uv >/dev/null || curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR=/usr/local/bin sh
cd "$APP"
export UV_PYTHON_INSTALL_DIR=/opt/uv-python
[ -d .venv ] || uv venv --python 3.12 .venv
chmod -R a+rX /opt/uv-python
uv pip install --python .venv/bin/python -r backend/requirements.txt -r backend/requirements-voice.txt
chown -R agent:agent "$APP"
chmod 600 "$APP/.env"

install -m 644 deploy/server/chorkesar-agent.service /etc/systemd/system/chorkesar-agent.service
install -m 755 deploy/server/agent-zaxira /usr/local/bin/agent-zaxira
echo "30 2 * * * root /usr/local/bin/agent-zaxira" > /etc/cron.d/agent-zaxira
systemctl daemon-reload
systemctl enable chorkesar-agent
echo "TAYYOR"
