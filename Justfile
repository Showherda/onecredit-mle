set shell := ["bash", "-euo", "pipefail", "-c"]
set windows-shell := ["C:/Program Files/Git/bin/bash.exe", "-euo", "pipefail", "-c"]
# Pass settings from a local .env file (such as POSTGRES_PORT) to every recipe.
set dotenv-load

default: setup

# Install the producer's dependencies.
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

# Run the tests.
test:
    uv run pytest
