set shell := ["bash", "-euo", "pipefail", "-c"]
set windows-shell := ["C:/Program Files/Git/bin/bash.exe", "-euo", "pipefail", "-c"]
# Pass settings from a local .env file (such as POSTGRES_PORT) to every recipe.
set dotenv-load

default: setup

# Install dependencies.
setup:
    uv sync --locked

# Start Postgres (with pgvector) and RabbitMQ, and wait until both are healthy.
up:
    docker compose up -d --wait

# Stop everything and delete the volumes.
down:
    docker compose down -v

# Replay the registry feed onto the company-events queue.
publish:
    uv run python -m producer.publish

# Read the company-events queue into Postgres, until stopped.
consume:
    uv run python -m app.consumer

# Serve the similar-companies service on http://localhost:8000 (set SERVICE_PORT to change the port).
serve:
    uv run uvicorn app.service:app --port "${SERVICE_PORT:-8000}"

# Compare the candidate embedding models (downloads all of them).
compare:
    uv run python -m evaluation.compare_models

# Run the tests.
test:
    uv run pytest
