"""Turns text into vectors with the configured models."""

from collections.abc import Sequence
from functools import lru_cache
from typing import Final

import numpy as np
from sentence_transformers import SentenceTransformer

from app.config import EMBEDDING_MODELS

_CACHE_SIZE: Final = 10_000  # Distinct texts. Many companies share a description.


class Embedder:
    def __init__(self, model_keys: Sequence[str]):
        """Loads each model, downloading it on first use. The keys are those of EMBEDDING_MODELS."""
        self._models = {
            key: SentenceTransformer(EMBEDDING_MODELS[key].name, device="cpu") for key in model_keys
        }
        # Returns {model key: vector}. A text seen before is not computed again.
        self.embed = lru_cache(maxsize=_CACHE_SIZE)(self._embed)

    def _embed(self, text: str) -> dict[str, np.ndarray]:
        # Vectors are normalised to length 1, as the model authors advise for comparing them.
        return {
            key: model.encode(EMBEDDING_MODELS[key].prefix + text, normalize_embeddings=True, show_progress_bar=False)
            for key, model in self._models.items()
        }
