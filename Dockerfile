FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY neuroroute ./neuroroute
RUN pip install --no-cache-dir ".[api,live]"
EXPOSE 8000
CMD ["uvicorn", "neuroroute.api:app", "--host", "0.0.0.0", "--port", "8000"]
