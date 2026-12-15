FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    FORMIR_ROOT=/app \
    FORMIR_STATE_DIR=/var/lib/formir

WORKDIR /app

COPY backend/requirements.lock /tmp/requirements.lock
RUN pip install --no-cache-dir -r /tmp/requirements.lock && rm -f /tmp/requirements.lock

COPY backend /app/backend
COPY skills /app/skills
COPY demos /app/demos
COPY evals/golden /app/evals/golden
COPY evals/regressions /app/evals/regressions
COPY evals/schemas /app/evals/schemas
COPY evals/human_labels.jsonl /app/evals/human_labels.jsonl
COPY evals/results/.gitkeep /app/evals/results/.gitkeep
COPY evals/skill_patches/.gitkeep /app/evals/skill_patches/.gitkeep
COPY scripts /app/scripts

RUN pip install --no-cache-dir --no-deps --no-build-isolation /app/backend \
    && groupadd --system formir \
    && useradd --system --gid formir --create-home formir \
    && mkdir -p /var/lib/formir/data /var/lib/formir/traces /var/lib/formir/evals/regressions /var/lib/formir/evals/skill_patches \
    && chown -R formir:formir /app /var/lib/formir

USER formir

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)"

CMD ["uvicorn", "formir.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
