#!/usr/bin/env bash
set -euo pipefail

# MySQL manager: start / stop / status / check. Uses django-my.cnf next to this script.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CONFIG="$SCRIPT_DIR/django-my.cnf"
INSTALLED_CONFIG=/etc/mysql/conf.d/django-my.cnf
SERVICE_NAME=mysql

root() {
    if [ "$(id -u)" -eq 0 ]; then "$@"; else sudo "$@"; fi
}

svc() { root service "$SERVICE_NAME" "$@"; }

up() { svc status >/dev/null 2>&1; }

case "${1:-}" in
    start)
        if up; then
            echo "MySQL is already running"
            exit 0
        fi
        root install -d -m 0755 "$(dirname "$INSTALLED_CONFIG")"
        root install -m 0644 "$CONFIG" "$INSTALLED_CONFIG"
        svc start
        for _ in $(seq 1 20); do up && break; sleep 0.5; done
        if up; then
            echo "MySQL started (service: $SERVICE_NAME)"
        else
            echo "Failed to start MySQL"
            exit 1
        fi
        ;;
    stop)
        if ! up; then
            echo "MySQL is not running"
            exit 0
        fi
        svc stop
        for _ in $(seq 1 20); do up || break; sleep 0.5; done
        if up; then
            echo "Failed to stop MySQL"
            exit 1
        fi
        echo "MySQL stopped"
        ;;
    status)
        if up; then
            echo "MySQL is running (service: $SERVICE_NAME)"
        else
            echo "MySQL is not running"
            exit 1
        fi
        echo "Source config: $CONFIG"
        echo "Installed config: $INSTALLED_CONFIG"
        ;;
    check)
        echo "Source config: $CONFIG"
        echo "Installed config: $INSTALLED_CONFIG"
        if [ ! -f "$CONFIG" ]; then
            echo "Source config file not found"
            exit 1
        fi
        if [ ! -f "$INSTALLED_CONFIG" ]; then
            echo "Installed config file not found"
            exit 1
        fi
        if cmp -s "$CONFIG" "$INSTALLED_CONFIG"; then
            echo "Config file matches"
        else
            echo "Config file differs from source"
            exit 1
        fi
        ;;
    *)
        echo "Usage: $0 {start|stop|status|check}"
        exit 1
        ;;
esac
