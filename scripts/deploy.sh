#!/bin/bash
# Kodni serverga yuklab, agentni qayta ishga tushiradi: bash scripts/deploy.sh
set -euo pipefail
cd "$(dirname "$0")/.."
SRV=root@5.222.104.239
KEY=~/.ssh/nca_hetzner
(cd frontend && npm run build >/dev/null)
rsync -az --delete --exclude .venv --exclude android --exclude node_modules --exclude .git --exclude data --exclude .env \
  --exclude '*.pt' -e "ssh -i $KEY" ./ "$SRV:/opt/chorkesar-agent/"
ssh -i "$KEY" "$SRV" 'cd /opt/chorkesar-agent && uv pip install -q --python .venv/bin/python -r backend/requirements.txt -r backend/requirements-voice.txt && chown -R agent:agent . && chmod 600 .env && systemctl restart chorkesar-agent && sleep 8 && systemctl is-active chorkesar-agent && curl -s http://127.0.0.1:8080/healthz'
