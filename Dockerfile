FROM python:3.12-slim

WORKDIR /app

ENV PYTHONUNBUFFERED=1
ENV PYTHONDONTWRITEBYTECODE=1

# Create non-root user and data directory
RUN groupadd -r deepseek_proxy && useradd -r -g deepseek_proxy -d /data deepseek_proxy \
    && mkdir -p /data \
    && chown -R deepseek_proxy:deepseek_proxy /data /app

# Copy requirements first to leverage Docker layer caching
COPY requirements.txt .

RUN --mount=type=cache,target=/root/.cache/pip,uid=0,gid=0 \
    pip install --upgrade pip \
    && pip install -r requirements.txt

# Copy and install application
COPY pyproject.toml README.md ./
COPY src/ ./src/
RUN pip install --no-cache-dir .

COPY --chown=deepseek_proxy:deepseek_proxy docker-entrypoint.sh /app/docker-entrypoint.sh
RUN chmod +x /app/docker-entrypoint.sh

USER deepseek_proxy:deepseek_proxy

ENV HOME=/data
ENV DATA_DIR=/data
ENV HOST=0.0.0.0
ENV PORT=9000
ENV NGROK=false

EXPOSE 9000

HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:9000/healthz')"

ENTRYPOINT ["/app/docker-entrypoint.sh"]
