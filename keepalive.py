#!/usr/bin/env python3
"""
Keep-alive pinger for NexusIQ Render backend.

Pings /healthz every 10 minutes to prevent the Render free-tier web service
from spinning down due to inactivity. Render free services spin down after
~15 minutes idle; a cold start can take 50+ seconds on the first request.

Run in the background:
    python keepalive.py

Or on Windows, schedule with Task Scheduler to run this script every 10 min.
"""
import time
import urllib.request
import urllib.error
import sys

HEALTH_URL = "https://nexusiq-api-muheedshaik6843.onrender.com/healthz"
INTERVAL_SECONDS = 600  # 10 minutes (Render spins down after ~15 min idle)

def ping():
    try:
        req = urllib.request.Request(HEALTH_URL)
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = resp.read().decode()
            print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {resp.status} {body}", flush=True)
            return True
    except urllib.error.HTTPError as e:
        print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] HTTP {e.code} {e.reason}", flush=True)
    except Exception as exc:
        print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] Error: {exc}", flush=True)
    return False

if __name__ == "__main__":
    print(f"Keep-alive started. Pinging {HEALTH_URL} every {INTERVAL_SECONDS}s (Ctrl+C to stop).", flush=True)
    try:
        while True:
            ping()
            time.sleep(INTERVAL_SECONDS)
    except KeyboardInterrupt:
        print("Stopped.", flush=True)
        sys.exit(0)
