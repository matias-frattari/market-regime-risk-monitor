"""Describe the point-in-time HMM states v2 as stored in ``fact_regimes_v2`` (pure).

Read-only diagnostics ahead of ADR 0008: nothing is refitted and no threshold or label is
introduced. Every mean is over the **labelled trading days** of a state, not the HMM emission
means. Only the ``point_in_time`` variant is described; ``full_sample`` rows are ignored.
Prints aggregates only (counts, means, medians, dates): never prices or returns.
"""

import pandas as pd

from mrm.regimes.report import _day, _pct
from mrm.regimes.report_v2 import episodes
from mrm.regimes.rules import REGIME_LABELS
from mrm.regimes.v2 import POINT_IN_TIME

VOL, NFCI, CURVE = "spy_vol_60d", "nfci_value", "t10y2y_value"
MEAN_COLUMNS: tuple[str, ...] = ("vol_mean", "nfci_mean", "curve_mean")
SEGMENT_COLUMNS: tuple[str, ...] = ("segment", "train_end_date", "first_day", "last_day", "days")


def point_in_time_rows(frame: pd.DataFrame) -> pd.DataFrame:
    """The ``point_in_time`` rows of a ``fact_regimes_v2`` frame, indexed by trade_date."""
    pit = frame[frame["variant"] == POINT_IN_TIME].copy()
    pit.index = pd.DatetimeIndex(pd.to_datetime(pit["trade_date"]), name="trade_date")
    return pit.sort_index()


def refit_segments(pit: pd.DataFrame) -> pd.DataFrame:
    """Runs of consecutive labelled days with the same ``train_end_date`` (one per fit).

    Warm-up rows (NULL train_end_date) are excluded. ``first_day`` of each segment is the refit
    day of that fit (segment 0 = the first fit R_0).
    """
    key = pit["train_end_date"].map(lambda v: None if pd.isna(v) else str(pd.Timestamp(v).date()))
    runs = episodes(key).reset_index(drop=True)
    return pd.DataFrame(
        {
            "segment": range(len(runs)),
            "train_end_date": pd.to_datetime(runs["regime"]),
            "first_day": runs["start"],
            "last_day": runs["end"],
            "days": runs["days"].astype(int),
        },
        columns=list(SEGMENT_COLUMNS),
    )


def _means(rows: pd.DataFrame) -> dict[str, float]:
    return {
        "vol_mean": rows[VOL].mean(),
        "nfci_mean": rows[NFCI].mean(),
        "curve_mean": rows[CURVE].mean(),
    }


def state_profile(pit: pd.DataFrame) -> pd.DataFrame:
    """Per state: days, share of labelled days, mean / median SPY 60d vol, mean NFCI and
    T10Y2Y, share of days with T10Y2Y < 0 (over the days with a known T10Y2Y)."""
    labelled = int(pit["regime"].notna().sum())
    rows = []
    for label in REGIME_LABELS:
        part = pit[pit["regime"] == label]
        known = part[CURVE].notna()
        rows.append(
            {
                "regime": label,
                "days": len(part),
                "share": len(part) / labelled if labelled else float("nan"),
                **_means(part),
                "vol_median": part[VOL].median(),
                "inverted_days": int((part[CURVE] < 0).sum()),
                "curve_known_days": int(known.sum()),
            }
        )
    return pd.DataFrame(rows)


def stress_episodes(pit: pd.DataFrame, segments: pd.DataFrame) -> pd.DataFrame:
    """Runs of ``stress`` with their means and their position relative to the refits.

    ``starts_on_refit``: the first day is a refit day (R_0 included). ``ends_on_refit``: the
    last day closes a segment that is not the last one, i.e. the next trading day is a refit.
    ``reaches_end``: the last day is the last point-in-time trading day.
    """
    runs = episodes(pit["regime"])
    runs = runs[runs["regime"] == "stress"].reset_index(drop=True)
    refit_days = set(segments["first_day"])
    closing_days = set(segments["last_day"].iloc[:-1])
    last_day = pit.index.max()
    rows = []
    for run in runs.itertuples(index=False):
        part = pit.loc[run.start : run.end]
        rows.append(
            {
                "start": run.start,
                "end": run.end,
                "days": int(run.days),
                **_means(part),
                "starts_on_refit": run.start in refit_days,
                "ends_on_refit": run.end in closing_days,
                "reaches_end": run.end == last_day,
            }
        )
    columns = ["start", "end", "days", *MEAN_COLUMNS, "starts_on_refit", "ends_on_refit",
               "reaches_end"]  # fmt: skip
    return pd.DataFrame(rows, columns=columns)


def segment_profile(pit: pd.DataFrame, segments: pd.DataFrame) -> pd.DataFrame:
    """Per refit segment x state: days and means over the labelled days of that state."""
    rows = []
    for seg in segments.itertuples(index=False):
        part = pit.loc[seg.first_day : seg.last_day]
        for label in REGIME_LABELS:
            days = part[part["regime"] == label]
            rows.append(
                {"segment": seg.segment, "regime": label, "days": len(days), **_means(days)}
            )
    return pd.DataFrame(rows, columns=["segment", "regime", "days", *MEAN_COLUMNS])


def _num(value: float, fmt: str) -> str:
    return "-" if pd.isna(value) else format(value, fmt)


def _means_cells(row: object) -> str:
    return (
        f"{_num(row.vol_mean, '.1%'):>8}{_num(row.nfci_mean, '+.2f'):>8}"
        f"{_num(row.curve_mean, '+.2f'):>8}"
    )


def _yes(flag: bool) -> str:
    return "yes" if flag else "no"


def format_diagnose_v2(frame: pd.DataFrame) -> list[str]:
    """Lines of the ``mrm regimes-v2-diagnose`` report (``frame`` = fact_regimes_v2)."""
    pit = point_in_time_rows(frame)
    labelled = pit[pit["regime"].notna()]
    segments = refit_segments(pit)
    lines = [
        f"fact_regimes_v2 point_in_time: {len(pit)} rows, {len(labelled)} labelled "
        f"({_day(labelled.index.min())} .. {_day(labelled.index.max())}), "
        f"{len(segments)} refit segments (from train_end_date); full_sample ignored",
        "means are over the LABELLED trading days of each state, NOT the HMM emission means; "
        "vol = SPY 60-day realised vol (annualised), NFCI and T10Y2Y as of each day",
    ]

    lines += ["", "1) profile per state"]
    lines.append(
        f"  {'regime':<9}{'days':>6}{'share':>9}{'vol mean':>10}{'vol med':>9}"
        f"{'NFCI':>8}{'T10Y2Y':>8}{'T10Y2Y<0':>18}"
    )
    for row in state_profile(pit).itertuples(index=False):
        share = _pct(row.inverted_days, row.curve_known_days).strip()
        inverted = f"{row.inverted_days}/{row.curve_known_days} {share}"
        lines.append(
            f"  {row.regime:<9}{row.days:>6}{_num(row.share, '.1%'):>9}"
            f"{_num(row.vol_mean, '.1%'):>10}{_num(row.vol_median, '.1%'):>9}"
            f"{_num(row.nfci_mean, '+.2f'):>8}{_num(row.curve_mean, '+.2f'):>8}{inverted:>18}"
        )

    eps = stress_episodes(pit, segments)
    lines += [
        "",
        "2) stress episodes (starts on refit = first day is a refit day, R_0 included; ends on "
        "refit = next trading day is a refit; to end = reaches the last day of the data)",
        f"  {'start':<12}{'end':<12}{'days':>5}{'vol':>8}{'NFCI':>8}{'T10Y2Y':>8}"
        f"{'starts on refit':>17}{'ends on refit':>15}{'to end':>8}",
    ]
    for e in eps.itertuples(index=False):
        lines.append(
            f"  {str(_day(e.start)):<12}{str(_day(e.end)):<12}{e.days:>5}{_means_cells(e)}"
            f"{_yes(e.starts_on_refit):>17}{_yes(e.ends_on_refit):>15}{_yes(e.reaches_end):>8}"
        )
    lines.append(
        f"  episodes {len(eps)}: starting on a refit {int(eps['starts_on_refit'].sum())}, "
        f"ending the day before a refit {int(eps['ends_on_refit'].sum())}, "
        f"reaching the end of the data {int(eps['reaches_end'].sum())}"
    )

    profile = segment_profile(pit, segments)
    lines += [
        "",
        "3) per refit segment and state: days / mean vol / mean NFCI / mean T10Y2Y "
        "(labelled days, NOT emission means)",
    ]
    for seg in segments.itertuples(index=False):
        lines.append(
            f"  segment {seg.segment:>2}  train end {_day(seg.train_end_date)}  "
            f"labels {_day(seg.first_day)} .. {_day(seg.last_day)} ({seg.days} days)"
        )
        for row in profile[profile["segment"] == seg.segment].itertuples(index=False):
            lines.append(f"    {row.regime:<9}{row.days:>5}{_means_cells(row)}")
    return lines
