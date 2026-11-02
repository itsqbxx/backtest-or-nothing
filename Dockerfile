# The web app and API in one container: python -m backtester serve on port 8000.
# Run history and the candle cache live in /app/data; mount a volume there to keep them.
# The DeepSeek API key comes from the DEEPSEEK_API_KEY environment variable at run time,
# never from the image.
# The React frontend (frontend/) is built in a Node stage; only its output, plain files,
# goes into the final image, so the server runs no Node.
FROM node:26-slim AS frontend
WORKDIR /src/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
# Writes /src/backtester/web_beta (vite.config.ts: outDir).
RUN npm run build

FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY pyproject.toml README.md constraints.txt ./
COPY backtester ./backtester
COPY --from=frontend /src/backtester/web_beta ./backtester/web_beta
RUN pip install --constraint constraints.txt . && rm -rf build *.egg-info

# The server settings that /api/parse fills in when a text leaves them out.
COPY examples/settings ./examples/settings

RUN useradd --create-home --uid 10001 app && mkdir data && chown app:app data
USER app

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4)"]

# 0.0.0.0 inside the container only; which outside addresses reach it is set in compose.yaml.
CMD ["python", "-m", "backtester", "serve", "--host", "0.0.0.0", "--port", "8000"]
