# AeroBrief 後端容器（Render / Fly.io / Cloud Run / 任何 Docker 主機皆可）
#   docker build -t aerobrief-api backend
#   docker run -p 8000:8000 -e AVWX_TOKEN=xxx aerobrief-api
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PORT=8000

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY main.py notam_parser.py ratelimit.py vatspy.py ./
COPY data ./data

# 以非 root 身分執行
RUN useradd --create-home --uid 10001 app
USER app

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import os,urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"PORT\"]}/api/status', timeout=4)"

# 限流與快取都是單程序記憶體內實作，固定 1 個 worker
CMD ["sh", "-c", "exec uvicorn main:app --host 0.0.0.0 --port ${PORT} --workers 1"]
