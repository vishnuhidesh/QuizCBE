FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Install system dependencies for PostgreSQL, Pillow, and healthchecks
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    libpq-dev \
    libjpeg62-turbo-dev \
    zlib1g-dev \
    curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --upgrade pip && pip install -r requirements.txt

# Download Tailwind standalone CLI and frontend vendor assets during build for zero external runtime dependencies
RUN curl -fsSL https://github.com/tailwindlabs/tailwindcss/releases/download/v3.4.17/tailwindcss-linux-x64 -o /usr/local/bin/tailwindcss \
    && chmod +x /usr/local/bin/tailwindcss

COPY . .

# Build Tailwind CSS and ensure vendor JS directory exists
RUN mkdir -p /app/static/vendor /app/staticfiles /app/media \
    && curl -fsSL https://unpkg.com/htmx.org@2.0.4/dist/htmx.min.js -o /app/static/vendor/htmx.min.js \
    && curl -fsSL https://cdn.jsdelivr.net/npm/alpinejs@3.14.8/dist/cdn.min.js -o /app/static/vendor/alpine.min.js \
    && curl -fsSL https://cdn.jsdelivr.net/npm/chart.js@4.4.7/dist/chart.umd.min.js -o /app/static/vendor/chart.umd.min.js \
    && curl -fsSL https://cdn.jsdelivr.net/npm/chart.js@4.4.7/dist/chart.umd.js.map -o /app/static/vendor/chart.umd.js.map \
    && tailwindcss -i /app/static/css/tailwind.input.css -o /app/static/css/tailwind.css --minify

RUN chmod +x /app/docker/entrypoint.sh

# Create non-root user
RUN addgroup --system appgroup && adduser --system --ingroup appgroup appuser \
    && chown -R appuser:appgroup /app

USER appuser

EXPOSE 8000 8001

ENTRYPOINT ["/app/docker/entrypoint.sh"]
