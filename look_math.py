"""The arithmetic behind Look groups: one vector per site, clusters, and confident names. No model, no network."""

from __future__ import annotations

import numpy as np


def site_vector(vectors: np.ndarray, keep: list[bool]) -> np.ndarray | None:
    """Unit-length mean of the kept image vectors, or None when no image is kept."""
    rows = vectors[np.array(keep, dtype=bool)] if len(keep) else vectors[:0]
    if len(rows) == 0:
        return None
    m = rows.mean(axis=0)
    n = np.linalg.norm(m)
    return m / n if n else m


def cluster(V: np.ndarray, k: int = 40, seed: int = 1) -> np.ndarray:
    """Group labels for the rows of V; k shrinks for small inputs. Deterministic for the same input."""
    if len(V) < 2:
        return np.zeros(len(V), dtype=int)
    from sklearn.cluster import KMeans

    k = max(2, min(k, len(V) // 10, len(V)))
    return KMeans(k, n_init=10, random_state=seed).fit(V).labels_


def softmax_scores(image_vec: np.ndarray, text_matrix: np.ndarray, scale: float = 100.0) -> np.ndarray:
    sc = text_matrix @ image_vec
    z = np.exp(scale * (sc - sc.max()))
    return z / z.sum()


def name_group(probs: np.ndarray, names: list[str], min_p: float = 0.30, min_lead: float = 0.10) -> str | None:
    """The best style name only when it is probable enough and clearly ahead of the runner-up."""
    order = np.argsort(-probs)
    best = float(probs[order[0]])
    second = float(probs[order[1]]) if len(order) > 1 else 0.0
    if best >= min_p and best - second >= min_lead - 1e-9:
        return names[int(order[0])]
    return None
