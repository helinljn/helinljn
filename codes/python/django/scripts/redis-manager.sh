#!/usr/bin/env bash
set -euo pipefail

# Redis manager: start / stop / status. Uses redis.conf next to this script.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CONFIG="$SCRIPT_DIR/redis.conf"
PID_FILE=/run/redis/redis-server.pid
HOST=127.0.0.1
PORT=6379

root() {
    if [ "$(id -u)" -eq 0 ]; then "$@"; else sudo "$@"; fi
}

redis_user() {
    if [ "$(id -un)" = redis ]; then "$@"; else sudo -u redis "$@"; fi
}

up() { redis-cli -h "$HOST" -p "$PORT" PING >/dev/null 2>&1; }

pid() {
    cat "$PID_FILE" 2>/dev/null || pgrep -f "redis-server.*redis.conf" 2>/dev/null || true
}

case "${1:-}" in
    start)
        if up; then
            echo "Redis is already running (PID: $(pid))"
            exit 0
        fi
        root install -d -o redis -g redis /run/redis /var/log/redis /var/lib/redis
        redis_user redis-server "$CONFIG"
        for _ in $(seq 1 20); do up && break; sleep 0.5; done
        if up; then
            echo "Redis started (PID: $(pid)) on $HOST:$PORT"
        else
            echo "Failed to start Redis"
            exit 1
        fi
        ;;
    stop)
        if ! up; then
            echo "Redis is not running"
            exit 0
        fi
        redis-cli -h "$HOST" -p "$PORT" SHUTDOWN SAVE >/dev/null 2>&1 || true
        for _ in $(seq 1 20); do up || break; sleep 0.5; done
        if up; then
            p="$(pid)"
            if [ -n "$p" ]; then
                echo "Graceful shutdown timed out; sending TERM to PID $p"
                root kill -TERM "$p" 2>/dev/null || true
                for _ in $(seq 1 10); do up || break; sleep 0.5; done
            fi
            if up; then
                echo "Failed to stop Redis"
                exit 1
            fi
        fi
        echo "Redis stopped"
        ;;
    status)
        if up; then
            echo "Redis is running (PID: $(pid)) on $HOST:$PORT"
        else
            echo "Redis is not running"
            exit 1
        fi
        ;;
    *)
        echo "Usage: $0 {start|stop|status}"
        exit 1
        ;;
esac
