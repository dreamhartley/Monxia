# ================================
# Stage 1: Build frontend
# ================================
FROM node:20-alpine AS frontend-builder

WORKDIR /app/frontend

# Copy frontend dependency files
COPY frontend/package.json frontend/package-lock.json* ./

# Install dependencies
RUN npm ci

# Copy frontend source code
COPY frontend/ ./

# Build frontend (outputs to ../backend/dist)
RUN npm run build

# ================================
# Stage 2: Python runtime
# ================================
FROM python:3.12-slim AS runtime

WORKDIR /app

# Copy backend dependency file
COPY backend/requirements.txt ./backend/

# Debian 13（trixie）的 python:3.12-slim 精简掉了 libatomic1，而 Playwright 自带的
# Node 驱动依赖 libatomic.so.1：缺它时 `playwright install` 直接以 127 退出，
# 也就轮不到 --with-deps 去补系统库。故必须先装 libatomic1，再调用 playwright。
RUN apt-get update \
    && apt-get install -y --no-install-recommends libatomic1 \
    && rm -rf /var/lib/apt/lists/*

# Install Python dependencies
# 抓取 Danbooru 需要 Playwright 的 Chromium（含系统依赖）
RUN pip install --no-cache-dir -r backend/requirements.txt \
    && python -m playwright install --with-deps chromium

# Copy backend source code
COPY backend/ ./backend/

# Copy frontend build output from stage 1 (already built to backend/dist)
COPY --from=frontend-builder /app/backend/dist ./backend/dist

# Create data directories (for database and images)
# Directory structure:
#   /app/data/artists.db      - Artist database
#   /app/data/config.db       - Config database
#   /app/data/artist_images/  - Artist sample images
#   /app/data/backgrounds/    - Login background images
RUN mkdir -p /app/data/artist_images /app/data/backgrounds

# Set environment variables
ENV FLASK_APP=backend/app.py
ENV FLASK_ENV=production
ENV PYTHONUNBUFFERED=1
# Data directory environment variable (database and images stored here)
ENV DATA_DIR=/app/data

# Expose port
EXPOSE 5000

# Declare data volume
VOLUME ["/app/data"]

# Switch working directory to backend
WORKDIR /app/backend

# Startup command
CMD ["python", "run.py"]
