# One container that serves both the website and the API.
FROM node:22-slim AS client
WORKDIR /client
COPY client/package.json client/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY client/ ./
RUN npm run build

FROM python:3.13-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    # Return freed memory to the system sooner; matters on 512 MB hosts.
    MALLOC_ARENA_MAX=2 \
    CLIENT_DIR=/app/client DATA_DIR=/tmp/floatchat \
    # Hosting platforms put a proxy in front. Trust its headers so the rate limit sees
    # real visitor addresses. If you expose this container directly, set 127.0.0.1.
    FORWARDED_ALLOW_IPS=*
WORKDIR /app/server
COPY server/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY server/main.py ./
COPY server/app ./app
COPY server/services ./services
COPY server/seed ./seed
COPY --from=client /client/dist /app/client
RUN useradd --create-home floatchat
USER floatchat
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
    CMD python -c "import os,urllib.request;urllib.request.urlopen(f'http://127.0.0.1:{os.getenv(\"PORT\",\"8000\")}/health',timeout=4)"
# One worker: the live data is held in memory, and one process serves many visitors.
CMD ["sh", "-c", "exec uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000}"]
