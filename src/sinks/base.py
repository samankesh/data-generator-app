"""Abstract base class for all output sinks."""
from __future__ import annotations

from abc import ABC, abstractmethod

import pandas as pd


class BaseSink(ABC):

    @abstractmethod
    def write(self, df: pd.DataFrame, batch_num: int) -> int:
        """Write one batch DataFrame. Returns number of rows actually written."""
        ...

    def close(self) -> None:
        """Release any resources (sockets, connections, file handles)."""

    @property
    def label(self) -> str:
        """Short human-readable destination description for logs."""
        return "unknown"
