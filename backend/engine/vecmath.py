"""Pure vector math for the A2 semantic layer (no DB / app imports — safe to use
from anywhere without circular imports)."""
from typing import List

import numpy as np

# Raw-cosine window that maps to 0-100 on the percentage scale. With
# nomic-embed-text, unrelated texts sit ~0.25-0.40, clearly related ~0.55-0.75,
# near-identical ~0.85+. Clamped, so a 0.90 "match" is still 100, not 214.
SEMANTIC_LOW = 0.30
SEMANTIC_HIGH = 0.70

# Feed semantic search only adds jobs whose normalized score is at least this.
SEMANTIC_SEARCH_FLOOR = 8.0


def cosine(a: List[float], b: List[float]) -> float:
    """Plain cosine similarity between two vectors (Ollama returns L2-normalized
    vectors, but we normalize anyway — it is one cheap op)."""
    va = np.asarray(a, dtype=np.float64)
    vb = np.asarray(b, dtype=np.float64)
    na = np.linalg.norm(va)
    nb = np.linalg.norm(vb)
    if na == 0 or nb == 0:
        return 0.0
    return float(np.dot(va, vb) / (na * nb))


def normalize_semantic(raw: float) -> float:
    """Map a raw embedding cosine (SEMANTIC_LOW..SEMANTIC_HIGH window) onto the
    0-100 percentage scale used by match scores. Clamped: below the window is 0,
    above is 100."""
    if raw <= SEMANTIC_LOW:
        return 0.0
    if raw >= SEMANTIC_HIGH:
        return 100.0
    return round((raw - SEMANTIC_LOW) / (SEMANTIC_HIGH - SEMANTIC_LOW) * 100.0, 2)
