FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml README.md ./
COPY neuroroute ./neuroroute
# The knowledge base files: python -m neuroroute.ops.seed loads them into Qdrant.
COPY docs/kb ./docs/kb
# Editable install keeps the package at /app/neuroroute, so it finds /app/docs/kb.
RUN pip install --no-cache-dir -e ".[api,live]" \
    && mkdir -p /app/eval_results \
    && useradd --create-home --uid 10001 app && chown -R app /app
USER app
EXPOSE 8000
# One worker: chat memory fallbacks, evaluation jobs and the tuner live in this process.
CMD ["uvicorn", "neuroroute.api:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
