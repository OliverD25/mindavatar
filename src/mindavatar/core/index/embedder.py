import warnings
from collections.abc import Sequence
from typing import Protocol

import numpy as np
from numpy.typing import NDArray

MODEL_NAME = "BAAI/bge-m3"
BATCH_SIZE = 64
# Statements are short and book passages are 150 to 300 words, so 512 tokens is enough.
# bge-m3 would allow 8192, which only makes every batch slower.
MAX_SEQ_LENGTH = 512

Vectors = NDArray[np.float32]


class Embedder(Protocol):
    """Turns texts into unit-length vectors, so a dot product is the cosine."""

    name: str
    dim: int
    warnings: list[str]

    def encode(self, texts: Sequence[str]) -> Vectors: ...


class BgeM3Embedder:
    """The real model. sentence-transformers and torch load on first use, never at import."""

    name = MODEL_NAME

    def __init__(self) -> None:
        self.warnings: list[str] = []
        self.dim = 1024
        self._model: object | None = None

    def _load(self) -> object:
        if self._model is None:
            import torch
            from sentence_transformers import SentenceTransformer

            device = "cuda" if torch.cuda.is_available() else "cpu"
            if device == "cpu":
                text = "no GPU found: the embedder runs on the CPU and will be slow"
                self.warnings.append(text)
                warnings.warn(text, stacklevel=2)
            model = SentenceTransformer(MODEL_NAME, device=device)
            model.max_seq_length = MAX_SEQ_LENGTH
            if device == "cuda":
                model.half()
            # sentence-transformers 5 renamed this method; the old name warns.
            size = getattr(model, "get_embedding_dimension", None) or (
                model.get_sentence_embedding_dimension
            )
            self.dim = int(size() or self.dim)
            self._model = model
        return self._model

    def encode(self, texts: Sequence[str]) -> Vectors:
        model = self._load()
        vectors = model.encode(  # type: ignore[attr-defined]
            list(texts),
            batch_size=BATCH_SIZE,
            normalize_embeddings=True,
            convert_to_numpy=True,
            show_progress_bar=False,
        )
        return np.asarray(vectors, dtype=np.float32)


def make_embedder() -> Embedder:
    return BgeM3Embedder()
