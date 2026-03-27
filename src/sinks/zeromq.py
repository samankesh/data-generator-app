"""ZeroMQ sink — publishes each row as a message on a ZeroMQ socket.

Three patterns:

  push_bind     PUSH socket that binds to tcp://*:PORT.
                Downstream consumers connect as PULL.
                Best for: streaming to a single aggregator or Spark Structured Streaming.

  push_connect  PUSH socket that connects to tcp://HOST:PORT.
                Useful when a remote PULL server is already running.

  pub_bind      PUB socket that binds to tcp://*:PORT.
                Consumers subscribe (optionally filtering by topic).
                Best for: broadcast to multiple consumers simultaneously.

Message format: one JSON string per DataFrame row.
For pub_bind with a non-empty topic, messages are sent as multipart:
    [topic_bytes, json_payload_bytes]
"""
from __future__ import annotations

import logging

import pandas as pd

from src.sinks.base import BaseSink

logger = logging.getLogger(__name__)


class ZeroMQSink(BaseSink):

    def __init__(
        self,
        endpoint: str,
        zmq_pattern: str,  # push_bind | push_connect | pub_bind
        topic: str = "",
        message_format: str = "json",
    ) -> None:
        try:
            import zmq
        except ImportError:
            raise ImportError(
                "pyzmq is required for the ZeroMQ sink. "
                "Add 'pyzmq>=25.0.0' to requirements.txt and reinstall."
            )

        self.endpoint = endpoint
        self.zmq_pattern = zmq_pattern
        self.topic_bytes = topic.encode() if topic else b""
        self.message_format = message_format

        self._ctx = zmq.Context()

        if zmq_pattern == "pub_bind":
            self._socket = self._ctx.socket(zmq.PUB)
            self._socket.bind(endpoint)
            logger.info("ZeroMQSink: PUB socket bound at %s", endpoint)

        elif zmq_pattern == "push_bind":
            self._socket = self._ctx.socket(zmq.PUSH)
            self._socket.bind(endpoint)
            logger.info("ZeroMQSink: PUSH socket bound at %s", endpoint)

        elif zmq_pattern == "push_connect":
            self._socket = self._ctx.socket(zmq.PUSH)
            self._socket.connect(endpoint)
            logger.info("ZeroMQSink: PUSH socket connected to %s", endpoint)

        else:
            self._ctx.term()
            raise ValueError(
                f"Unknown ZeroMQ pattern: {zmq_pattern!r}. "
                "Choose push_bind, push_connect, or pub_bind."
            )

    def write(self, df: pd.DataFrame, batch_num: int) -> int:
        # Coerce timestamps and NaN → None for clean JSON
        df = df.copy()
        for col in df.select_dtypes(include=["datetime64[ns]", "datetime64[ns, UTC]"]).columns:
            df[col] = df[col].astype(str)
        for col in df.columns:
            if df[col].dtype == object:
                df[col] = df[col].where(df[col].notna(), None)

        sent = 0
        for _, row in df.iterrows():
            payload = row.to_json().encode()
            if self.zmq_pattern == "pub_bind" and self.topic_bytes:
                self._socket.send_multipart([self.topic_bytes, payload])
            else:
                self._socket.send(payload)
            sent += 1

        logger.info("ZeroMQSink: sent %d messages via %s to %s", sent, self.zmq_pattern, self.endpoint)
        return sent

    def close(self) -> None:
        try:
            self._socket.close(linger=0)
            self._ctx.term()
            logger.info("ZeroMQSink: closed %s", self.endpoint)
        except Exception as exc:
            logger.warning("ZeroMQSink: error on close — %s", exc)

    @property
    def label(self) -> str:
        return f"{self.endpoint} [{self.zmq_pattern}]"
