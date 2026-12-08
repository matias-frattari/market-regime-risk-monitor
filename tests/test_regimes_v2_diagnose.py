# SYNTHETIC — not real market data: hand-built fact_regimes_v2 rows and the synthetic
# warehouse of tests/regimes_v2_synthetic.py.
import hashlib
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import pytest

from mrm.config import load_regime_rules
from mrm.regimes import run_diagnose_v2, run_v2
from mrm.regimes.diagnose_v2 import (
    format_diagnose_v2,
    point_in_time_rows,
    refit_segments,
    segment_profile,
    state_profile,
    stress_episodes,
)
from mrm.regimes.v2 import COLUMNS_V2
from mrm.storage.db import DB_PATH_ENV, connect
from mrm.storage.schema import TABLES, create_schema
from tests.regimes_v2_synthetic import SMALL_CFG, load_v2_warehouse

# Rows 0-2 warm-up (NULL); segments (fits) start at rows 3 (R_0), 9, 15 and 22.
SEGMENT_STARTS = (3, 9, 15, 22)
LABELS = (
    [None] * 3
    + ["stress", "calm", "tension", "calm", "stress", "stress"]  # 3..8: R_0 start; ends pre-refit
    + ["calm", "tension", "tension", "stress", "stress", "stress"]  # 9..14
    + ["stress", "stress", "calm", "tension", "tension", "calm", "tension"]  # 15..21: crosses 15
    + ["stress", "stress", "stress", "calm", "tension", "tension", "stress", "stress"]  # 22..29
)
N = len(LABELS)
DAYS = pd.bdate_range("2020-01-02", periods=N)
STRESS_ROWS = [3, 7, 8, 12, 13, 14, 15, 16, 22, 23, 24, 28, 29]
NAN_CURVE_ROW = 28


def _train_end(i: int) -> pd.Timestamp | None:
    starts = [s for s in SEGMENT_STARTS if s <= i]
    return DAYS[starts[-1] - 1] if starts else None


def _vol(i: int) -> float:
    return i / 100


def _nfci(i: int) -> float:
    return i / 10 - 1


def _curve(i: int) -> float:
    return np.nan if i == NAN_CURVE_ROW else (0.5 if i % 2 == 0 else -0.5)


def synthetic_frame() -> pd.DataFrame:
    """SYNTHETIC fact_regimes_v2 frame: the PIT rows above plus full_sample rows that are
    all ``stress`` with another train_end_date (must be ignored)."""
    pit = pd.DataFrame(
        {
            "trade_date": DAYS,
            "variant": "point_in_time",
            "is_point_in_time": True,
            "regime": LABELS,
            "spy_vol_60d": [_vol(i) for i in range(N)],
            "nfci_value": [_nfci(i) for i in range(N)],
            "t10y2y_value": [_curve(i) for i in range(N)],
            "train_end_date": [_train_end(i) for i in range(N)],
        }
    )
    full = pit.assign(
        variant="full_sample",
        is_point_in_time=False,
        regime="stress",
        spy_vol_60d=9.0,
        train_end_date=DAYS[-1],
    )
    return pd.concat([pit, full], ignore_index=True)


@pytest.fixture
def pit() -> pd.DataFrame:
    return point_in_time_rows(synthetic_frame())


def test_point_in_time_rows_ignore_full_sample(pit: pd.DataFrame) -> None:
    assert len(pit) == N
    assert (pit["variant"] == "point_in_time").all()
    assert pit.index.is_monotonic_increasing


def test_refit_segments_from_train_end_date(pit: pd.DataFrame) -> None:
    seg = refit_segments(pit)
    ends = [*SEGMENT_STARTS[1:], N]
    assert seg["segment"].tolist() == [0, 1, 2, 3]
    assert seg["first_day"].tolist() == [DAYS[s] for s in SEGMENT_STARTS]
    assert seg["last_day"].tolist() == [DAYS[e - 1] for e in ends]
    assert seg["days"].tolist() == [e - s for s, e in zip(SEGMENT_STARTS, ends, strict=True)]
    assert seg["train_end_date"].tolist() == [DAYS[s - 1] for s in SEGMENT_STARTS]
    assert seg["days"].sum() == N - SEGMENT_STARTS[0]  # warm-up excluded


def test_state_profile_by_hand(pit: pd.DataFrame) -> None:
    profile = state_profile(pit).set_index("regime")
    labelled = N - SEGMENT_STARTS[0]
    for label in ("calm", "tension", "stress"):
        rows = [i for i, x in enumerate(LABELS) if x == label]
        row = profile.loc[label]
        assert row["days"] == len(rows)
        assert row["share"] == pytest.approx(len(rows) / labelled)
        assert row["vol_mean"] == pytest.approx(np.mean([_vol(i) for i in rows]))
        assert row["vol_median"] == pytest.approx(np.median([_vol(i) for i in rows]))
        assert row["nfci_mean"] == pytest.approx(np.mean([_nfci(i) for i in rows]))
        assert row["curve_mean"] == pytest.approx(np.nanmean([_curve(i) for i in rows]))
    stress = profile.loc["stress"]
    assert stress["days"] == len(STRESS_ROWS)
    assert stress["vol_median"] == pytest.approx(0.15)
    assert stress["curve_known_days"] == len(STRESS_ROWS) - 1  # the NaN T10Y2Y is not counted
    assert stress["inverted_days"] == sum(1 for i in STRESS_ROWS if i % 2 == 1)  # 6
    assert profile["days"].sum() == labelled


def test_stress_episodes_refit_edges(pit: pd.DataFrame) -> None:
    eps = stress_episodes(pit, refit_segments(pit))
    got = [
        (d.start, d.end, d.days, d.starts_on_refit, d.ends_on_refit, d.reaches_end)
        for d in eps.itertuples(index=False)
    ]
    assert got == [
        (DAYS[3], DAYS[3], 1, True, False, False),  # starts on R_0
        (DAYS[7], DAYS[8], 2, False, True, False),  # ends the day before the refit at row 9
        (DAYS[12], DAYS[16], 5, False, False, False),  # crosses the refit at row 15
        (DAYS[22], DAYS[24], 3, True, False, False),  # starts on an intermediate refit
        (DAYS[28], DAYS[29], 2, False, False, True),  # reaches the end: not "ends on refit"
    ]
    crossing = eps.iloc[2]
    assert crossing["vol_mean"] == pytest.approx(np.mean([_vol(i) for i in range(12, 17)]))
    assert crossing["nfci_mean"] == pytest.approx(np.mean([_nfci(i) for i in range(12, 17)]))
    last = eps.iloc[4]
    assert last["curve_mean"] == pytest.approx(_curve(29))  # NaN at row 28 skipped


def test_segment_profile_by_hand(pit: pd.DataFrame) -> None:
    seg = refit_segments(pit)
    profile = segment_profile(pit, seg)
    assert len(profile) == 3 * len(seg)
    assert profile["days"].sum() == N - SEGMENT_STARTS[0]
    # Segment 2 (rows 15..21): stress only on rows 15 and 16, so the crossing episode is split.
    row = profile[(profile["segment"] == 2) & (profile["regime"] == "stress")].iloc[0]
    assert row["days"] == 2
    assert row["vol_mean"] == pytest.approx((_vol(15) + _vol(16)) / 2)
    single = profile[(profile["segment"] == 0) & (profile["regime"] == "tension")].iloc[0]
    assert single["days"] == 1  # row 5 is the only tension day of segment 0


def test_format_lists_every_block(pit: pd.DataFrame) -> None:
    lines = format_diagnose_v2(synthetic_frame())
    text = "\n".join(lines)
    assert "4 refit segments (from train_end_date); full_sample ignored" in text
    assert "NOT the HMM emission means" in text
    for block in ("1) profile per state", "2) stress episodes", "3) per refit segment"):
        assert block in text
    assert "episodes 5: starting on a refit 2, ending the day before a refit 1, " in text
    assert "reaching the end of the data 1" in text
    assert sum(line.startswith("  segment ") for line in lines) == 4
    assert "900.0%" not in text  # full_sample vol (9.0) never shows up


# --- CLI ----------------------------------------------------------------------------------


def _table_counts(con: duckdb.DuckDBPyConnection) -> dict[str, int]:
    return {t: con.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in TABLES}


def _fill(con: duckdb.DuckDBPyConnection) -> None:
    load_v2_warehouse(con)
    assert run_v2.main([], con=con, model=SMALL_CFG, rules=load_regime_rules(), adjustments=[]) == 0


def test_cli_on_synthetic_warehouse_writes_nothing(
    con: duckdb.DuckDBPyConnection, capsys: pytest.CaptureFixture[str]
) -> None:
    _fill(con)
    capsys.readouterr()
    before = _table_counts(con)
    stored = con.execute(f"SELECT {', '.join(COLUMNS_V2)} FROM fact_regimes_v2").df()
    assert run_diagnose_v2.main([], con=con) == 0
    out = capsys.readouterr().out
    assert _table_counts(con) == before
    assert con.execute(f"SELECT {', '.join(COLUMNS_V2)} FROM fact_regimes_v2").df().equals(stored)
    n_segments = stored.loc[stored["variant"] == "point_in_time", "train_end_date"].nunique()
    assert f"{n_segments} refit segments" in out
    assert "read-only: nothing written" in out


def test_cli_empty_table_exits_1(
    con: duckdb.DuckDBPyConnection, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_diagnose_v2.main([], con=con) == 1
    assert "run `mrm regimes-v2` first" in capsys.readouterr().out


def test_cli_missing_table_exits_1() -> None:
    bare = connect(":memory:")  # no schema
    try:
        assert run_diagnose_v2.main([], con=bare) == 1
    finally:
        bare.close()


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_cli_opens_the_file_read_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "warehouse.duckdb"
    file_con = connect(db)
    create_schema(file_con)
    _fill(file_con)
    file_con.close()
    digest = _sha256(db)
    monkeypatch.setenv(DB_PATH_ENV, str(db))
    capsys.readouterr()
    assert run_diagnose_v2.main([]) == 0
    assert "1) profile per state" in capsys.readouterr().out
    assert _sha256(db) == digest
    assert sorted(p.name for p in tmp_path.iterdir()) == ["warehouse.duckdb"]  # no WAL left


def test_cli_missing_warehouse_exits_1_and_creates_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = tmp_path / "missing" / "warehouse.duckdb"
    monkeypatch.setenv(DB_PATH_ENV, str(db))
    assert run_diagnose_v2.main([]) == 1
    assert not db.parent.exists()
