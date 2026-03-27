"""
Sampling functions — one standalone function per distribution type.

Each function has explicit Python keyword-only defaults and is directly callable.
DISTRIBUTION_REGISTRY exposes metadata (description, param docs, defaults)
consumed by both the dispatch layer and the /api/schema/distributions endpoint.
"""
from __future__ import annotations

import uuid as _uuid
from datetime import datetime, timedelta

import numpy as np

from src.models import FieldDistribution


# ---------------------------------------------------------------------------
# Individual sampling functions — each has explicit defaults
# ---------------------------------------------------------------------------

def sample_normal(n: int, rng: np.random.Generator, *, mean: float = 0.0, std: float = 1.0) -> np.ndarray:
    return rng.normal(loc=mean, scale=std, size=n)


def sample_lognormal(
    n: int, rng: np.random.Generator, *, mean: float = 0.0, sigma: float = 1.0, shift: float = 0.0
) -> np.ndarray:
    return rng.lognormal(mean=mean, sigma=sigma, size=n) + shift


def sample_uniform(n: int, rng: np.random.Generator, *, min: float = 0.0, max: float = 1.0) -> np.ndarray:
    return rng.uniform(low=min, high=max, size=n)


def sample_exponential(n: int, rng: np.random.Generator, *, scale: float = 1.0) -> np.ndarray:
    return rng.exponential(scale=scale, size=n)


def sample_poisson(n: int, rng: np.random.Generator, *, lambda_: float = 1.0) -> np.ndarray:
    return rng.poisson(lam=lambda_, size=n)


def sample_bernoulli(n: int, rng: np.random.Generator, *, p: float = 0.5) -> np.ndarray:
    return rng.binomial(1, p, size=n).astype(bool)


def sample_categorical(
    n: int,
    rng: np.random.Generator,
    *,
    categories: list | None = None,
    weights: list | None = None,
) -> np.ndarray:
    if categories is None:
        categories = ["a", "b", "c"]
    if weights is not None:
        total = sum(weights)
        weights = [w / total for w in weights]
    return rng.choice(categories, size=n, p=weights)


def sample_constant(n: int, rng: np.random.Generator, *, value: object = None) -> np.ndarray:
    return np.full(n, value)


def sample_uuid(n: int, rng: np.random.Generator) -> np.ndarray:
    return np.array([_uuid.uuid4().hex[:12] for _ in range(n)])


def sample_timestamp_sequence(
    n: int,
    rng: np.random.Generator,
    *,
    start_offset_seconds: float = 0,
    freq_seconds: float = 1,
    jitter_seconds: float = 0,
) -> np.ndarray:
    base = datetime.utcnow() - timedelta(seconds=start_offset_seconds)
    offsets = np.arange(n) * freq_seconds
    if jitter_seconds > 0:
        offsets = offsets + rng.uniform(-jitter_seconds, jitter_seconds, size=n)
    return np.array([base + timedelta(seconds=float(o)) for o in offsets])


# ---------------------------------------------------------------------------
# Registry — single source of truth for distributions + their metadata
# ---------------------------------------------------------------------------

DISTRIBUTION_REGISTRY: dict[str, dict] = {
    "normal": {
        "fn": sample_normal,
        "description": "Gaussian (bell curve) — symmetric around a mean. Good for measurements, sensor noise, and natural variation.",
        "params": {
            "mean": {"type": "float", "default": 0.0,  "description": "Center of the distribution"},
            "std":  {"type": "float", "default": 1.0,  "description": "Standard deviation (spread)", "min": 0.001},
        },
    },
    "lognormal": {
        "fn": sample_lognormal,
        "description": "Log-normal — right-skewed, always positive. Good for prices, durations, revenue, response times.",
        "params": {
            "mean":  {"type": "float", "default": 0.0,  "description": "Mean of the underlying normal (log-space)"},
            "sigma": {"type": "float", "default": 1.0,  "description": "Std dev of the underlying normal (log-space)", "min": 0.001},
            "shift": {"type": "float", "default": 0.0,  "description": "Additive shift after sampling — sets a minimum baseline"},
        },
    },
    "uniform": {
        "fn": sample_uniform,
        "description": "Uniformly random in [min, max) — every value equally likely.",
        "params": {
            "min": {"type": "float", "default": 0.0, "description": "Minimum value (inclusive)"},
            "max": {"type": "float", "default": 1.0, "description": "Maximum value (exclusive)"},
        },
    },
    "exponential": {
        "fn": sample_exponential,
        "description": "Exponential — models time between events or heavy-tailed amounts. Most values small, long tail large. Mean = scale.",
        "params": {
            "scale": {"type": "float", "default": 1.0, "description": "Mean of the distribution (1/rate)", "min": 0.001},
        },
    },
    "poisson": {
        "fn": sample_poisson,
        "description": "Poisson — discrete count data. Models number of events in a fixed interval.",
        "params": {
            "lambda": {"type": "float", "default": 1.0, "description": "Average rate (mean count per interval)", "min": 0.0},
        },
    },
    "bernoulli": {
        "fn": sample_bernoulli,
        "description": "Boolean True/False flag with a given probability. Good for is_fraud, is_anomaly, allowed.",
        "params": {
            "p": {"type": "float", "default": 0.5, "description": "Probability of True", "min": 0.0, "max": 1.0},
        },
    },
    "categorical": {
        "fn": sample_categorical,
        "description": "Sample from a fixed set of values with optional weights. Good for enums, statuses, regions.",
        "params": {
            "categories": {"type": "array",      "default": ["a", "b", "c"], "description": "List of possible values"},
            "weights":    {"type": "array|null", "default": None,             "description": "Relative sampling weights (null = uniform). Auto-normalised to sum to 1."},
        },
    },
    "constant": {
        "fn": sample_constant,
        "description": "Every row gets the same fixed value. Good for account IDs, tenant names.",
        "params": {
            "value": {"type": "any", "default": None, "description": "The constant value emitted for every row"},
        },
    },
    "uuid": {
        "fn": sample_uuid,
        "description": "Random 12-character hex UUID fragment — unique per row. Good for primary keys and correlation IDs.",
        "params": {},
    },
    "timestamp_sequence": {
        "fn": sample_timestamp_sequence,
        "description": "Evenly spaced timestamps with optional jitter — starts in the past, increments by freq_seconds per row.",
        "params": {
            "start_offset_seconds": {"type": "float", "default": 0,   "description": "How far in the past the first row starts (seconds)", "min": 0},
            "freq_seconds":         {"type": "float", "default": 1,   "description": "Interval between consecutive rows (seconds)", "min": 0.001},
            "jitter_seconds":       {"type": "float", "default": 0,   "description": "Random ±jitter applied to each timestamp (seconds)", "min": 0},
        },
    },
}


# ---------------------------------------------------------------------------
# Dispatch — merge user params over defaults, then call the matching function
# ---------------------------------------------------------------------------

def sample(dist: FieldDistribution, n: int, rng: np.random.Generator | None = None) -> np.ndarray:
    """Sample n values from dist, merging user params over registry defaults."""
    if rng is None:
        rng = np.random.default_rng()

    entry = DISTRIBUTION_REGISTRY.get(dist.type)
    if entry is None:
        raise ValueError(
            f"Unsupported distribution type: {dist.type!r}. "
            f"Available: {sorted(DISTRIBUTION_REGISTRY)}"
        )

    fn = entry["fn"]
    defaults = {k: v["default"] for k, v in entry.get("params", {}).items() if "default" in v}
    merged = {**defaults, **dist.params}

    # Rename JSON key "lambda" → Python kwarg "lambda_" to avoid keyword conflict
    if dist.type == "poisson" and "lambda" in merged:
        merged["lambda_"] = merged.pop("lambda")

    return fn(n, rng, **merged)
