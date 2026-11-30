"""Settings shared by the consumer and the service."""

import os
from dataclasses import dataclass
from typing import Final


@dataclass(frozen=True)
class EmbeddingModel:
    name: str  # Hugging Face model id.
    column: str  # Column in the companies table that holds this model's vectors.
    dimensions: int
    prefix: str = ""  # Text put in front of every input.


# The e5 authors require the "query: " prefix, also when comparing texts with each other.
EMBEDDING_MODELS: Final = {
    "e5-small": EmbeddingModel("intfloat/multilingual-e5-small", "embedding_e5_small", 384, "query: "),
    "e5-base": EmbeddingModel("intfloat/multilingual-e5-base", "embedding_e5_base", 768, "query: "),
    "bge-m3": EmbeddingModel("BAAI/bge-m3", "embedding_bge_m3", 1024),
}

# The model whose column the service searches.
SERVING_MODEL: Final = os.environ.get("SERVING_MODEL", "e5-small")
# The models the consumer embeds with, comma-separated. List several to compare them.
CONSUMER_MODELS: Final = tuple(key.strip() for key in os.environ.get("CONSUMER_MODELS", SERVING_MODEL).split(","))

QUEUE: Final = "company-events"

# Defaults match docker-compose.yml. These are local development credentials only.
_POSTGRES_PORT: Final = os.environ.get("POSTGRES_PORT", "5432")
_RABBITMQ_PORT: Final = os.environ.get("RABBITMQ_PORT", "5672")

# 127.0.0.1 and not localhost: the containers listen on that address only, and on Windows, trying localhost's IPv6
# address first delays every new connection.
DATABASE_URL: Final = os.environ.get(
    "DATABASE_URL", f"postgresql://postgres:postgres@127.0.0.1:{_POSTGRES_PORT}/companies"
)
RABBITMQ_URL: Final = os.environ.get("RABBITMQ_URL", f"amqp://guest:guest@127.0.0.1:{_RABBITMQ_PORT}/")
