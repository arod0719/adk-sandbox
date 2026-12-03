FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UI_HOST=0.0.0.0 \
    UI_PORT=9999

WORKDIR /app

# Create non-root runtime user and writable local data/static directories.
RUN useradd --create-home --shell /bin/bash appuser

COPY requirements.txt requirements-cloud.txt ./
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r requirements.txt -r requirements-cloud.txt

COPY gaming_assistant ./gaming_assistant
COPY ui ./ui
COPY evals ./evals

RUN mkdir -p /app/.adk /app/ui/static \
    && chown -R appuser:appuser /app

USER appuser

EXPOSE 9999

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:9999/healthz', timeout=3)"

CMD ["python3", "ui/server.py"]
