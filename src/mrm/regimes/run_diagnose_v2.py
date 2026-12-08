"""Describe the point-in-time HMM states v2 stored in ``fact_regimes_v2`` (read-only).

CLI::

    uv run mrm regimes-v2-diagnose

Opens the warehouse **read-only** and reads ``fact_regimes_v2`` only: no refit, no clean-layer
sync, no schema creation, nothing written. Prints aggregates only (``mrm.regimes.diagnose_v2``).

Exit codes: 0 success, 1 no warehouse or no labelled point-in-time rows (run
``mrm regimes-v2`` first).
"""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

import duckdb

from mrm.regimes.diagnose_v2 import format_diagnose_v2
from mrm.regimes.io import read_regimes_v2
from mrm.regimes.v2 import POINT_IN_TIME
from mrm.storage.db import IN_MEMORY, get_db_path

NO_DATA = "error: no labelled point_in_time rows in fact_regimes_v2; run `mrm regimes-v2` first"


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="mrm regimes-v2-diagnose",
        description="Read-only profile of the point-in-time HMM states in fact_regimes_v2.",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None, *, con: duckdb.DuckDBPyConnection | None = None) -> int:
    """CLI entry point. ``con`` is injectable for tests; otherwise the warehouse is opened
    read-only and never created."""
    _parse_args(argv)
    own_con = con is None
    if own_con:
        path = get_db_path()
        if path == IN_MEMORY or not Path(path).is_file():
            print(f"error: no warehouse at {path}; run the pipeline first")
            return 1
        con = duckdb.connect(path, read_only=True)
    try:
        try:
            frame = read_regimes_v2(con)
        except duckdb.CatalogException:
            print(NO_DATA)
            return 1
    finally:
        if own_con:
            con.close()

    pit = frame[frame["variant"] == POINT_IN_TIME]
    if not pit["regime"].notna().any():
        print(NO_DATA)
        return 1
    for line in format_diagnose_v2(frame):
        print(line)
    print("")
    print("read-only: nothing written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
