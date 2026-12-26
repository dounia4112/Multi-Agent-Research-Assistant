"""Small statistics helpers, kept dependency-free."""
import random
from statistics import mean


def cohen_kappa(a: list, b: list, categories: list | None = None, weights: str | None = None) -> float | None:
    """Cohen's kappa between two raters. weights="quadratic" for ordinal scales such as 1-5.

    Returns None when kappa is undefined (e.g. both raters always gave the same single label).
    """
    if len(a) != len(b) or not a:
        raise ValueError("need two non-empty rating lists of equal length")
    cats = categories or sorted(set(a) | set(b))
    idx = {c: i for i, c in enumerate(cats)}
    k, n = len(cats), len(a)

    observed = [[0.0] * k for _ in range(k)]
    for x, y in zip(a, b):
        observed[idx[x]][idx[y]] += 1
    row = [sum(r) for r in observed]
    col = [sum(observed[i][j] for i in range(k)) for j in range(k)]

    def w(i, j):
        if weights == "quadratic":
            return (i - j) ** 2 / (k - 1) ** 2 if k > 1 else 0.0
        return 0.0 if i == j else 1.0

    disagree_obs = sum(w(i, j) * observed[i][j] for i in range(k) for j in range(k)) / n
    disagree_exp = sum(w(i, j) * row[i] * col[j] for i in range(k) for j in range(k)) / n ** 2
    if disagree_exp == 0:
        return None
    return 1 - disagree_obs / disagree_exp


def bootstrap_mean_ci(deltas: list[float], samples: int = 2000, confidence: float = 0.95,
                      seed: int = 0) -> tuple[float, float, float]:
    """Mean of paired differences with a percentile bootstrap confidence interval."""
    if not deltas:
        return 0.0, 0.0, 0.0
    rng = random.Random(seed)
    n = len(deltas)
    means = sorted(mean(rng.choices(deltas, k=n)) for _ in range(samples))
    lo = means[int((1 - confidence) / 2 * samples)]
    hi = means[min(samples - 1, int((1 + confidence) / 2 * samples))]
    return mean(deltas), lo, hi
