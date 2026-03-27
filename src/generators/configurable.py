from __future__ import annotations
import numpy as np
import pandas as pd
from src.generators.base import BaseGenerator
from src.generators.distributions import sample
from src.generators.patterns import PATTERN_REGISTRY, apply_post_ops
from src.models import FieldDistribution, FieldSchema


class ConfigurableGenerator(BaseGenerator):
    """A generator fully driven by a JSON config dict."""

    def __init__(self, config: dict) -> None:
        self._config = config
        self.name = config["name"]
        self.description = config.get("description", "")

    # ------------------------------------------------------------------
    # BaseGenerator contract
    # ------------------------------------------------------------------

    def schema(self) -> list[FieldSchema]:
        """Return only the user-tunable (non-internal) fields."""
        return [
            FieldSchema(
                name=f["name"],
                type=f["type"],
                distribution=FieldDistribution(**f["distribution"]),
            )
            for f in self._config["fields"]
            if not f.get("internal", False)
        ]

    def default_distributions(self) -> dict[str, FieldDistribution]:
        """Include ALL fields (including internal) so they get sampled."""
        return {
            f["name"]: FieldDistribution(**f["distribution"])
            for f in self._config["fields"]
        }

    def generate(
        self,
        n_rows: int,
        distributions: dict[str, FieldDistribution],
        resolved_fields: dict[str, np.ndarray] | None = None,
    ) -> pd.DataFrame:
        dists = self.merged_distributions(distributions)
        rng = np.random.default_rng()
        resolved = resolved_fields or {}

        # 1. Sample every field in the config (including internal ones)
        data: dict[str, object] = {}
        for field_spec in self._config["fields"]:
            name = field_spec["name"]
            if name in resolved:
                # Use pre-resolved correlated values; skip distribution sampling
                series = pd.Series(resolved[name])
                if len(series) != n_rows:
                    # Pad or trim to match effective row count
                    if len(series) < n_rows:
                        extra = sample(dists[name], n_rows - len(series), rng)
                        series = pd.concat([series, pd.Series(extra)], ignore_index=True)
                    else:
                        series = series.iloc[:n_rows]
            else:
                values = sample(dists[name], n_rows, rng)
                series = pd.Series(values)
            post_ops = field_spec.get("post", [])
            if post_ops:
                series = apply_post_ops(series, post_ops)
            data[name] = series.values

        df = pd.DataFrame(data)

        # 2. Apply transforms in order
        for transform in self._config.get("transforms", []):
            pattern_name = transform["pattern"]
            fn = PATTERN_REGISTRY.get(pattern_name)
            if fn is None:
                raise ValueError(f"Unknown pattern: {pattern_name}")
            df = fn(df, transform.get("params", {}), rng)

        # 3. Return only the declared output columns in order
        output_fields = self._config.get("output_fields", [])
        if output_fields:
            # Add any columns that were created by transforms but not listed (safety net)
            return df[[f for f in output_fields if f in df.columns]]

        # Fallback: drop internal fields, return everything else
        internal = {f["name"] for f in self._config["fields"] if f.get("internal", False)}
        return df.drop(columns=[c for c in internal if c in df.columns])
