#!/bin/bash
# Kamera va tarozi serverini noutbuk kamerasi bilan ishga tushirish (macOS kamera ruxsatini so'raydi)
cd "/Users/asadbek/Downloads/chorkesar-ai-agent"
echo "Kamera serveri ishga tushmoqda... (to'xtatish: Ctrl+C yoki oynani yoping)"
CAMERAS_CONFIG=config/cameras.local.yaml .venv/bin/python -m app.vision.worker
