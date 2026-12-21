# syntax=docker/dockerfile:1.7

# ---------------------------------------------------------------------------
# lens-harness runtime image — pure Python 3.13 stdlib (zero pip dependencies)
# Prebuilt Studio/Docs bundles (webapp/dist) and showcase page (site/) ship
# directly in the repository; use `docker compose --profile build run --rm webapp-build`
# whenever you modify webapp/src/.
# ---------------------------------------------------------------------------
FROM python:3.13-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONUTF8=1 \
    LENS_PORT=8000 \
    LENS_TRACE=traces/r_70b323a6.jsonl \
    LENS_TRACE_DIR=/data/traces/studio \
    LENS_KB_PATH=/data/kb/kb.json \
    LENS_KG_PATH=/data/kg/kg.json \
    LENS_VARS_PATH=/data/vars/vars.json \
    LENS_STOCK_PORTFOLIO_PATH=/data/stock/portfolio.json \
    LENS_PLUGIN_PATH=/data/plugins

WORKDIR /app

# Non-root runtime user owning /app and /data.
RUN groupadd --gid 1000 lens \
    && useradd --uid 1000 --gid 1000 --create-home --shell /bin/sh lens \
    && mkdir -p /data/traces/studio /data/kb /data/kg /data/vars /data/stock /data/plugins \
    && chown -R lens:lens /app /data

# Application code, built frontend bundles, showcase site, examples, and pinned traces.
COPY --chown=lens:lens lens_harness ./lens_harness
COPY --chown=lens:lens examples ./examples
COPY --chown=lens:lens webapp/dist ./webapp/dist
COPY --chown=lens:lens site ./site
COPY --chown=lens:lens traces ./traces
COPY --chown=lens:lens docker/entrypoint.sh /usr/local/bin/lens-entrypoint.sh

# Normalize line endings (safe on Windows checkouts) and mark executable.
RUN sed -i 's/\r$//' /usr/local/bin/lens-entrypoint.sh \
    && chmod 0755 /usr/local/bin/lens-entrypoint.sh

USER lens

EXPOSE 8000
VOLUME ["/data"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
  CMD python3 -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"LENS_PORT\", \"8000\")}/api/health', timeout=3)" || exit 1

ENTRYPOINT ["/usr/local/bin/lens-entrypoint.sh"]
CMD ["serve"]
