#!/bin/sh
set -eu

# Ensure persistent data subdirectories exist when /data is a fresh volume.
mkdir -p \
  "${LENS_TRACE_DIR:-/data/traces/studio}" \
  "$(dirname "${LENS_KB_PATH:-/data/kb/kb.json}")" \
  "$(dirname "${LENS_KG_PATH:-/data/kg/kg.json}")" \
  "$(dirname "${LENS_VARS_PATH:-/data/vars/vars.json}")" \
  "$(dirname "${LENS_STOCK_PORTFOLIO_PATH:-/data/stock/portfolio.json}")" \
  "${LENS_PLUGIN_PATH:-/data/plugins}"

# Default mode or explicit `serve`: start the web workbench + trace server.
if [ "$#" -eq 0 ] || [ "$1" = "serve" ]; then
  if [ "${1:-}" = "serve" ]; then
    shift
  fi
  if [ "$#" -gt 0 ]; then
    exec python3 -m lens_harness serve "$@"
  fi
  TRACE="${LENS_TRACE:-}"
  PORT="${LENS_PORT:-8000}"
  set -- python3 -m lens_harness serve
  if [ -n "$TRACE" ]; then
    set -- "$@" "$TRACE"
    if [ -n "${LENS_COMPARE:-}" ]; then
      set -- "$@" "$LENS_COMPARE"
    fi
  fi
  set -- "$@" --host 0.0.0.0 --port "$PORT"
  if [ "${LENS_FOLLOW:-0}" = "1" ] || [ "${LENS_FOLLOW:-}" = "true" ]; then
    set -- "$@" --follow
  fi
  exec "$@"
fi

# Direct lens_harness CLI subcommands (`docker compose run --rm lens eval ...`).
case "$1" in
  run|show|dag|summary|checkpoints|state|watch|diff|eval|plugin)
    exec python3 -m lens_harness "$@"
    ;;
esac

# Arbitrary command passthrough (e.g. `sh`, `python3 -m tests.test_kernel`).
exec "$@"
