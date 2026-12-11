#!/bin/bash
# usage: run.sh [keep]  — fresh HA (unless keep), start, wait
pkill -f "hass -c /tmp/hatest" ; sleep 4
[ "$1" = keep ] || rm -rf /tmp/hatest/config/.storage /tmp/hatest/config/home-assistant_v2.db*
pgrep -f "http.server 8765" >/dev/null || (cd /tmp/hatest/web && nohup python3 -m http.server 8765 --bind 127.0.0.1 >/dev/null 2>&1 &)
nohup /tmp/havenv/bin/hass -c /tmp/hatest/config > /tmp/hatest/hass.log 2>&1 &
for i in $(seq 1 60); do curl -s --noproxy '*' -o /dev/null -w "%{http_code}" http://127.0.0.1:8123/api/onboarding 2>/dev/null | grep -q 200 && break; sleep 3; done
