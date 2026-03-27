from __future__ import annotations
from abc import ABC, abstractmethod
import numpy as np
import pandas as pd
from src.models import FieldDistribution, FieldSchema
from src.generators.distributions import sample


class BaseGenerator(ABC):
    name: str = "base"
    description: str = ""

    @abstractmethod
    def schema(self) -> list[FieldSchema]: ...

    @abstractmethod
    def generate(
        self,
        n_rows: int,
        distributions: dict[str, FieldDistribution],
        resolved_fields: dict[str, "np.ndarray"] | None = None,
    ) -> pd.DataFrame: ...

    def default_distributions(self) -> dict[str, FieldDistribution]:
        return {f.name: f.distribution for f in self.schema()}

    def merged_distributions(self, overrides: dict[str, FieldDistribution]) -> dict[str, FieldDistribution]:
        merged = self.default_distributions()
        for k, v in overrides.items():
            if k in merged:
                merged[k] = v
        return merged

    # Keep sample() as a convenience wrapper so any hand-written generators still work
    @staticmethod
    def sample(dist: FieldDistribution, n: int, rng: np.random.Generator | None = None) -> np.ndarray:
        return sample(dist, n, rng)
