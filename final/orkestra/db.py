"""Thin wrapper around the TuringDB client: one place for connection, queries and draft copies."""
from __future__ import annotations

import os
from contextlib import contextmanager

import pandas as pd


class Graph:
    """A connection to one company graph."""

    def __init__(self, name: str, host: str | None = None, port: int | None = None):
        from turingdb import TuringDB  # Only graph-backed runs need the driver.
        self.name = name
        self.client = TuringDB(host=host or os.getenv("TURINGDB_HOST", "localhost"),
                               port=port or int(os.getenv("TURINGDB_PORT", "6666")))
        self.client.set_graph(name)

    def q(self, cypher: str) -> pd.DataFrame:
        """Run a read query. Always return named properties: TuringDB returns ids for bare nodes."""
        return self.client.query(cypher)

    @contextmanager
    def draft(self):
        """A draft copy of the graph. Nothing written here reaches main: it is never submitted."""
        self.client.new_change()
        try:
            yield self
        finally:
            self.client.checkout("main")


def quote(value: str) -> str:
    """Quote a string for Cypher. Codes and ids only: rejects anything that could break out."""
    if not all(ch.isalnum() or ch in "_-:. " for ch in value):
        raise ValueError(f"unsafe value for a query: {value!r}")
    return '"' + value + '"'
