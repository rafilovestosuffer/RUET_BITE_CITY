#!/bin/bash
# Stop whatever listens on port 9000 and start the backend again (local development helper).
pid=$(netstat -ano | grep ":9000 " | grep LISTENING | awk '{print $5}' | head -1)
[ -n "$pid" ] && taskkill //PID $pid //F > /dev/null 2>&1
sleep 1
cd /e/RUET/backend && PYTHONIOENCODING=utf-8 nohup ../.venv/Scripts/python.exe -X utf8 -m uvicorn app.main:app --host 0.0.0.0 --port 9000 --log-level warning >> ../data/server.log 2>&1 &
sleep 4
curl -s -m 5 http://localhost:9000/health
