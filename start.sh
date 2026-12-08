#!/bin/bash
set -e

if [ "${OBSCURA_ENABLED:-true}" = "true" ] && command -v obscura >/dev/null 2>&1; then
    echo "Starting Obscura Headless CDP Browser on port 9222..."
    obscura serve --port 9222 >/tmp/obscura.log 2>&1 &
    sleep 1
fi

exec uvicorn web_server:app --host 0.0.0.0 --port "${PORT:-8000}" --workers 2 --access-log
