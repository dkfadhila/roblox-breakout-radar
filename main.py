#!/usr/bin/env python3
"""Undervisited Radar: Rank undervisited Roblox games likely to break 100k visits."""

from __future__ import annotations

import json
import math
from pathlib import Path
import statistics
import sys
from typing import Any

MAX_TOTAL_VISITS = 25_000
TARGET_VISITS = 100_000
MAX_OUTPUT = 10
MIN_SERIES_DAYS = 7
BREAKOUT_THRESHOLD = 0.75

INPUT_DIR = Path("/input")
OUTPUT_DIR = Path("/output")


def _get_field(record: dict[str, Any], keys: tuple[str, ...]) -> Any:
    for key in keys:
        if key in record and record[key] is not None:
            return record[key]
    return None


def _to_float(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        f = float(value)
        return f if math.isfinite(f) else None
    if isinstance(value, str):
        s = value.strip().replace(",", "")
        if not s:
            return None
        try:
            f = float(s)
        except ValueError:
            return None
        return f if math.isfinite(f) else None
    return None


def _extract_id(record: dict[str, Any]) -> str | None:
    raw = _get_field(
        record,
        (
            "id",
            "game_id",
            "gameId",
            "place_id",
            "placeId",
            "universe_id",
            "universeId",
        ),
    )
    if raw is None or isinstance(raw, (bool, list, dict)):
        return None
    game_id = str(raw)
    if not game_id.strip():
        return None
    return game_id


def _extract_daily_visits(record: dict[str, Any]) -> list[float] | None:
    raw = _get_field(
        record,
        (
            "daily_visits",
            "dailyVisits",
            "visits_last_14_days",
            "visitsLast14Days",
            "last_14_days",
            "last14Days",
            "daily",
        ),
    )
    if not isinstance(raw, list) or len(raw) < MIN_SERIES_DAYS:
        return None

    series: list[float] = []
    for item in raw:
        val: float | None
        if isinstance(item, dict):
            val = _to_float(_get_field(item, ("visits", "count", "value")))
        else:
            val = _to_float(item)
        if val is None or val < 0.0:
            return None
        series.append(val)

    return series[-14:]


def _extract_records(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [r for r in payload if isinstance(r, dict)]
    if isinstance(payload, dict):
        for key in ("games", "snapshot", "data", "items", "records"):
            inner = payload.get(key)
            if isinstance(inner, list):
                return [r for r in inner if isinstance(r, dict)]
            if isinstance(inner, dict):
                nested = _extract_records(inner)
                if nested:
                    return nested
    return []


def _theil_sen_log_slope(series: list[float]) -> float:
    """Robust median pairwise slope of log(1 + visits) over time."""
    n = len(series)
    logs = [math.log1p(v) for v in series]
    slopes: list[float] = []
    for i in range(n - 1):
        yi = logs[i]
        for j in range(i + 1, n):
            slopes.append((logs[j] - yi) / (j - i))
    return statistics.median(slopes) if slopes else 0.0


def _clamp(val: float, lo: float = 0.0, hi: float = 1.0) -> float:
    if val < lo:
        return lo
    if val > hi:
        return hi
    return val


def _score_game(record: dict[str, Any]) -> tuple[str, float] | None:
    game_id = _extract_id(record)
    if game_id is None:
        return None

    total_visits = _to_float(
        _get_field(
            record,
            (
                "total_visits",
                "totalVisits",
                "visits",
                "total_visit_count",
                "totalVisitCount",
                "visit_count",
                "visitCount",
            ),
        )
    )
    if total_visits is None or total_visits < 0.0 or total_visits >= MAX_TOTAL_VISITS:
        return None

    series = _extract_daily_visits(record)
    if series is None:
        return None

    favorites = _to_float(
        _get_field(
            record,
            (
                "favorites",
                "favourites",
                "favorite_count",
                "favoriteCount",
                "favourite_count",
                "favouriteCount",
            ),
        )
    )
    if favorites is None or favorites < 0.0:
        favorites = 0.0

    session_len = _to_float(
        _get_field(
            record,
            (
                "avg_session_min",
                "avgSessionMin",
                "avg_session_length",
                "avgSessionLength",
                "average_session_length",
                "averageSessionLength",
                "session_length",
                "sessionLength",
            ),
        )
    )
    if session_len is None or session_len < 0.0:
        session_len = 0.0

    days_since_release = _to_float(
        _get_field(
            record,
            (
                "days_since_release",
                "daysSinceRelease",
                "age_days",
                "ageDays",
            ),
        )
    )
    if days_since_release is None or days_since_release < 0.0:
        days_since_release = 90.0

    n = len(series)
    mid = n // 2
    week1 = series[:mid]
    week2 = series[mid:]

    w1_med = statistics.median(week1)
    w2_med = statistics.median(week2)
    last3_med = statistics.median(series[-3:])
    earlier_med = statistics.median(series[:-3])

    # Baseline traction guard: ignore negligible traffic noise
    if last3_med < 200.0 or w2_med < 30.0:
        return None

    # 1. Sustained growth ratios (median-based to resist single-day spikes)
    week_ratio = (w2_med + 15.0) / (w1_med + 15.0)
    recent_lift = (last3_med + 15.0) / (earlier_med + 15.0)
    slope = _theil_sen_log_slope(series)
    slope_w2 = _theil_sen_log_slope(week2)
    slope_last5 = _theil_sen_log_slope(series[-5:]) if n >= 5 else slope_w2

    # Hard trend gate: must show real sustained upward trajectory that is still active
    if (
        slope <= 0.025
        or slope_w2 < 0.10
        or slope_last5 < 0.06
        or week_ratio < 1.15
        or recent_lift < 1.15
    ):
        return None

    # 2. Single-day spike detection
    sorted_vals = sorted(series, reverse=True)
    max_val = sorted_vals[0]
    second_max = sorted_vals[1] if n >= 2 else max_val
    max_idx = series.index(max_val)
    rest = [v for i, v in enumerate(series) if i != max_idx]
    rest_med = statistics.median(rest) if rest else 0.0
    total_14d = sum(series)

    spike_vs_rest = max_val / max(rest_med, 1.0)
    spike_vs_second = max_val / max(second_max, 1.0)
    max_share = max_val / max(total_14d, 1.0)

    spike_penalty = 0.0
    if spike_vs_second >= 2.2 and spike_vs_rest >= 3.5:
        spike_penalty += _clamp((spike_vs_second - 2.0) / 4.0) * 0.45
    if max_share >= 0.38 and spike_vs_second >= 2.0:
        spike_penalty += _clamp((max_share - 0.35) / 0.35) * 0.35
    # Post-spike collapse: peak happened before last 2 days and traffic fell sharply
    if max_idx < n - 2 and last3_med < 0.55 * max_val:
        spike_penalty += _clamp((0.55 - last3_med / max(max_val, 1.0)) / 0.45) * 0.30

    # 3. Consistency: fraction of week2 days beating week1 median
    above_w1 = sum(1 for v in week2 if v > w1_med * 1.05) / max(len(week2), 1)

    # 4. 30-day projection toward 100k visits (damped, spike-resistant, anchored by recent slope)
    base_daily = 0.65 * last3_med + 0.35 * w2_med
    active_slope = min(slope, 0.5 * slope + 0.5 * slope_w2)
    eff_daily_growth = min(max(active_slope, 0.0) * 0.75, 0.13)
    projected_30d_add = 0.0
    for day in range(1, 31):
        # Gentle growth decay over the 30-day horizon
        decay = 1.0 - 0.25 * (day / 30.0)
        projected_30d_add += base_daily * math.exp(eff_daily_growth * decay * day)
    projected_total = total_visits + projected_30d_add
    proj_ratio = projected_total / TARGET_VISITS

    # Normalize sub-scores to [0, 1]
    slope_score = _clamp((slope - 0.02) / 0.14)
    momentum_score = _clamp((slope_w2 / max(slope, 1e-6)) / 1.1)
    week_score = _clamp(math.log(max(week_ratio, 1.0)) / math.log(3.0))
    recent_score = _clamp(math.log(max(recent_lift, 1.0)) / math.log(3.5))
    proj_score = _clamp(math.log1p(proj_ratio) / math.log1p(1.6))

    # Engagement signals
    fav_rate = favorites / max(total_visits, 100.0)
    fav_score = _clamp(fav_rate / 0.12)
    session_score = _clamp(math.log1p(session_len) / math.log1p(18.0))
    age_score = 1.0 / (1.0 + max(0.0, days_since_release - 14.0) / 75.0)

    # Weighted composite score
    raw_score = (
        0.22 * slope_score
        + 0.08 * momentum_score
        + 0.14 * week_score
        + 0.13 * recent_score
        + 0.22 * proj_score
        + 0.06 * above_w1
        + 0.06 * fav_score
        + 0.05 * session_score
        + 0.04 * age_score
    )
    final_score = raw_score - spike_penalty

    if final_score < BREAKOUT_THRESHOLD:
        return None

    return (game_id, final_score)


def rank_games(payload: Any) -> list[str]:
    records = _extract_records(payload)
    best_by_id: dict[str, float] = {}
    for rec in records:
        scored = _score_game(rec)
        if scored is None:
            continue
        game_id, score = scored
        prev = best_by_id.get(game_id)
        if prev is None or score > prev:
            best_by_id[game_id] = score

    ranked = sorted(best_by_id.items(), key=lambda item: (-item[1], item[0]))
    return [game_id for game_id, _ in ranked[:MAX_OUTPUT]]


def _format_answer(ids: list[str]) -> str:
    return json.dumps({"ranked": ids}, separators=(",", ":")) + "\n"


def _write_answer(out_path: Path, ids: list[str]) -> None:
    try:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(_format_answer(ids), encoding="utf-8")
    except OSError:
        pass


def _is_under_input_dir(path: Path) -> bool:
    try:
        path.resolve().relative_to(INPUT_DIR.resolve())
        return True
    except (OSError, ValueError):
        return False


def _resolve_io(argv: list[str]) -> tuple[Path | None, Path | None, bool]:
    """Resolve (input_path, output_path, abort_silently) from CLI args and /input."""
    if len(argv) >= 2:
        return Path(argv[0]), Path(argv[1]), False

    if len(argv) == 1:
        arg = argv[0]
        if "/" not in arg and "\\" not in arg and not arg.endswith(".in"):
            return INPUT_DIR / f"{arg}.in", OUTPUT_DIR / f"{arg}.out", False
        in_path = Path(arg)
        if _is_under_input_dir(in_path):
            out_path = OUTPUT_DIR / f"{in_path.stem}.out"
        elif in_path.suffix == ".in":
            out_path = in_path.with_suffix(".out")
        else:
            out_path = in_path.with_name(f"{in_path.name}.out")
        return in_path, out_path, False

    if INPUT_DIR.is_dir():
        try:
            in_files = sorted(
                p for p in INPUT_DIR.iterdir() if p.is_file() and p.suffix == ".in"
            )
        except OSError:
            in_files = []
        if len(in_files) == 1:
            in_path = in_files[0]
            return in_path, OUTPUT_DIR / f"{in_path.stem}.out", False
        if len(in_files) > 1:
            return None, None, True

    return None, None, False


def main() -> int:
    in_path, out_path, abort_silently = _resolve_io(sys.argv[1:])
    if abort_silently:
        return 0

    if in_path is not None and out_path is not None:
        try:
            raw_input = in_path.read_text(encoding="utf-8-sig")
        except OSError:
            _write_answer(out_path, [])
            return 0
        if not raw_input or not raw_input.strip():
            _write_answer(out_path, [])
            return 0
        try:
            payload = json.loads(raw_input)
        except (json.JSONDecodeError, ValueError):
            _write_answer(out_path, [])
            return 0
        _write_answer(out_path, rank_games(payload))
        return 0

    # Fallback: stdin -> stdout JSON (local pipe testing only)
    try:
        raw_input = sys.stdin.read()
    except OSError:
        return 0
    raw_input = raw_input.lstrip("\ufeff")
    if not raw_input or not raw_input.strip():
        return 0
    try:
        payload = json.loads(raw_input)
    except (json.JSONDecodeError, ValueError):
        return 0

    sys.stdout.write(_format_answer(rank_games(payload)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
