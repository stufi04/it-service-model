"""Turning text into vectors whose closeness reflects meaning.

The model runs locally (fastembed, ONNX Runtime), so no API key or network is
needed: the Docker image downloads it at build time.
"""

from functools import lru_cache

from fastembed import TextEmbedding

from app.config import get_settings


class FastEmbedEmbedder:
    def __init__(self, model: str) -> None:
        self.model = model  # stored with each vector (incident_embedding.model)
        self._model = TextEmbedding(model)  # loads (and on first use downloads) the model

    def embed(self, texts: list[str]) -> list[list[float]]:
        """One unit-length vector per text, so cosine similarity is a dot product."""
        return [vector.tolist() for vector in self._model.embed(texts)]


@lru_cache
def get_embedder() -> FastEmbedEmbedder:
    """The configured embedder, loaded once per process on first use."""
    return FastEmbedEmbedder(get_settings().embedding_model)
