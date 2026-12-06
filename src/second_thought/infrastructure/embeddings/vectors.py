"""Embedding validation shared by the cache, Ollama and retrieval."""

from collections.abc import Sequence

import numpy as np


def unit_vector(vector: Sequence[float], dim: int) -> tuple[float, ...]:
    array = np.asarray(vector, dtype=np.float64)
    if array.shape != (dim,) or not np.isfinite(array).all():
        raise ValueError("Invalid embedding dimensions or coordinates")
    scale = np.max(np.abs(array))
    if scale == 0:
        raise ValueError("Embedding has zero norm")
    scaled = array / scale
    return tuple(float(value) for value in scaled / np.linalg.norm(scaled))
