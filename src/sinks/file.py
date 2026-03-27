"""File sink — writes each batch as a file to a Unity Catalog Volume path.

File naming: <generator>_<YYYYMMDD_HHMMSS_ffffff>_<batch>.{ext}

JSON  → NDJSON (one JSON object per line) — Auto Loader compatible
CSV   → standard CSV with header
TXT   → tab-delimited with header

Write strategy
--------------
For /Volumes/ paths (UC Volumes), the Databricks Apps FUSE filesystem is
read-only without OBO token passthrough. We use the Databricks Files REST API
(PUT /api/2.0/fs/files/{path}) instead, which uses the same UC permissions
but goes through Databricks auth rather than the FUSE layer.

For all other paths (local, mounted storage), the original os.open() approach
is used unchanged.
"""
from __future__ import annotations

import io
import logging
import os
from datetime import datetime, timezone

import pandas as pd

from src.sinks.base import BaseSink

logger = logging.getLogger(__name__)

_EXT = {"json": "jsonl", "csv": "csv", "txt": "txt"}


def _write_via_files_api(content: bytes, volume_path: str) -> None:
    """
    Upload file content to a UC Volume via the Databricks Files REST API.

    PUT /api/2.0/fs/files/{path}  (path without leading slash)

    Requires DATABRICKS_HOST and DATABRICKS_TOKEN to be set in the environment.
    The token must belong to an identity with WRITE VOLUME on the target volume.
    """
    import urllib.request

    host  = os.environ.get("DATABRICKS_HOST", "").strip().rstrip("/")
    token = os.environ.get("DATABRICKS_TOKEN", "").strip()

    if not host or not token:
        raise EnvironmentError(
            "DATABRICKS_HOST and DATABRICKS_TOKEN must be set to write to UC Volumes "
            "via the Files API. Check the app environment configuration."
        )

    if not host.startswith("http"):
        host = f"https://{host}"

    # Strip leading slash — Files API path starts after /api/2.0/fs/files/
    api_path = volume_path.lstrip("/")
    url = f"{host}/api/2.0/fs/files/{api_path}"

    req = urllib.request.Request(
        url,
        data=content,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/octet-stream",
        },
        method="PUT",
    )
    urllib.request.urlopen(req, timeout=60)


class FileSink(BaseSink):

    def __init__(self, volume_path: str, file_format: str, generator_name: str) -> None:
        self.volume_path    = volume_path.rstrip("/")
        self.file_format    = file_format       # json | csv | txt
        self.generator_name = generator_name
        # Use Files API for /Volumes/ paths; direct filesystem for everything else
        self._use_files_api = self.volume_path.startswith("/Volumes/")

    def write(self, df: pd.DataFrame, batch_num: int) -> int:
        ts  = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")[:20]
        ext = _EXT.get(self.file_format, self.file_format)
        filename = f"{self.generator_name}_{ts}_{batch_num:06d}.{ext}"

        # Coerce timestamps to ISO strings before serialisation
        df = df.copy()
        for col in df.select_dtypes(include=["datetime64[ns]", "datetime64[ns, UTC]"]).columns:
            df[col] = df[col].astype(str)

        # Serialise to bytes in memory
        buf = io.BytesIO()
        if self.file_format == "json":
            df.to_json(buf, orient="records", lines=True, date_format="iso", force_ascii=False)
        elif self.file_format == "csv":
            df.to_csv(buf, index=False)
        elif self.file_format == "txt":
            df.to_csv(buf, index=False, sep="\t")
        else:
            df.to_json(buf, orient="records", lines=True)
        content = buf.getvalue()

        file_path = f"{self.volume_path}/{filename}"

        if self._use_files_api:
            # UC Volume path — use Databricks Files REST API (bypasses FUSE)
            _write_via_files_api(content, file_path)
            logger.info("FileSink[api]: wrote %d rows → %s", len(df), file_path)
        else:
            # Local / non-Volume path — use direct filesystem writes
            os.makedirs(self.volume_path, exist_ok=True)
            with open(file_path, "wb") as f:
                f.write(content)
            logger.info("FileSink[fs]: wrote %d rows → %s", len(df), file_path)

        return len(df)

    @property
    def label(self) -> str:
        return f"{self.volume_path} ({self.file_format})"
