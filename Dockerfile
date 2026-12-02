# IT Inventory application image. Runtime dependencies only (no pytest, no dev tools).
FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Unprivileged user; the application never runs as root.
RUN useradd --system --uid 10001 --user-group --no-create-home --shell /usr/sbin/nologin app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Application code (alembic.ini and migrations/ included when present; see .dockerignore).
COPY . .

# Git version baked in at build time (scripts/update passes --build-arg APP_VERSION=...).
ARG APP_VERSION=dev
ENV APP_VERSION=${APP_VERSION}

USER app
EXPOSE 8000

# --no-access-log: access logs would record query strings (e.g. people searches).
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
