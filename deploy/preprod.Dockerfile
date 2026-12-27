FROM node:22-bookworm-slim AS frontend
WORKDIR /build
COPY artflow/webapp/package*.json ./
RUN npm ci --no-audit --no-fund
COPY artflow/webapp/ ./
RUN npm run build
FROM python:3.12-slim
WORKDIR /app/backend
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/* && ffprobe -version >/dev/null
RUN useradd --uid 10001 --create-home --shell /usr/sbin/nologin apixmax
COPY backend/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/ ./
COPY --from=frontend /build/dist /app/artflow/webapp/dist
USER 10001:10001
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
CMD ["uvicorn","apix_max.test_runtime:app","--factory","--host","0.0.0.0","--port","8000","--no-access-log"]
