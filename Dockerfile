# AeroProof AI — public prototype, not a client delivery.
# Runs the HTTP API with simulated executors. No API keys are required;
# set AEROPROOF_LLM=anthropic and ANTHROPIC_API_KEY at run time to use Claude.
FROM python:3.12-slim

WORKDIR /app
COPY requirements.txt pyproject.toml ./
RUN pip install --no-cache-dir -r requirements.txt starlette uvicorn

COPY aeroproof ./aeroproof
COPY approvers.example.json ./
COPY data ./data
COPY evals/retrieval_cases.json ./evals/retrieval_cases.json

# Build the index at image build time so the container is ready to answer.
RUN python -m aeroproof ingest

ENV AEROPROOF_DB_PATH=/app/.aeroproof/index.sqlite
VOLUME ["/app/.aeroproof"]
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=3s CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8080/health').status==200 else 1)"

CMD ["python", "-m", "aeroproof", "serve", "--host", "0.0.0.0", "--port", "8080"]
