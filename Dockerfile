# KRISHIMA pilot — one image, one Render Web Service.
#
# stage 1: build the React app (Vite) from ./frontend
# stage 2: FastAPI serves ./static (the Vite build) and the API on the same origin,
#          so /support, /orders/:id, ... are real URLs and /api + /health are the API.
#
# Node 24 matches the toolchain the lockfile and tsbuildinfo were produced with; the
# frontend needs >= 20.19 for Vite 5, so a newer Node only moves that window forward.
FROM node:24-slim AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
# tsc -b + vite build -> /web/dist (types are checked, so a broken build fails here)
RUN npm run build

FROM python:3.12-slim AS api
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# psycopg[binary] ships its own libpq, so no build toolchain is needed.
RUN useradd --create-home --uid 10001 krishima

WORKDIR /app/backend
COPY backend/pyproject.toml backend/README.md ./
COPY backend/app ./app
RUN pip install --no-cache-dir .

COPY backend/alembic ./alembic
COPY backend/alembic.ini ./
COPY backend/scripts ./scripts
COPY --from=web /web/dist /app/static

RUN chmod +x scripts/render-entrypoint.sh && chown -R krishima:krishima /app
USER krishima

ENV FRONTEND_DIST_DIR=/app/static
# Render injects PORT at runtime; 8000 keeps a bare `docker run` working.
ENV PORT=8000
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import os,urllib.request as u;u.urlopen('http://127.0.0.1:%s/health'%os.environ.get('PORT','8000'),timeout=4)"

CMD ["./scripts/render-entrypoint.sh"]
