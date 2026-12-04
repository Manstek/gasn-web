FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends fonts-liberation \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 gasn \
    && useradd --uid 10001 --gid gasn --no-create-home --shell /usr/sbin/nologin gasn
COPY requirements.txt requirements-server.txt requirements-server.lock ./
RUN pip install -r requirements-server.txt
COPY . .
RUN mkdir -p /data/photo_store /data/media /app/staticfiles /app/import_reports \
    && chown -R gasn:gasn /data /app/staticfiles /app/import_reports
USER 10001:10001
CMD ["gunicorn", "--config", "deploy/lan/gunicorn.conf.py", "config.wsgi:application"]
