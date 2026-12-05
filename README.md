# Roblox Breakout Radar

Ranks undervisited Roblox games (`total_visits < 25,000`) most likely to break past `100,000` visits over the next ~30 days.

## Usage

```bash
python3 main.py < snapshot.json
```

- **Input**: One JSON snapshot on `stdin` (top-level array or `{"games": [...]}` / `{"snapshot": [...]}` / `{"data": [...]}` wrapper, supporting both `snake_case` and `camelCase` field names).
- **Output**: Ranked shortlist of at most 10 game IDs on `stdout`, one per line, best first. Only games clearing the breakout bar are emitted (quiet/flat snapshots may emit few or no IDs).

## Scoring Summary

1. **Eligibility & Noise Guard**: Requires `0 <= total_visits < 25,000`, a valid 14-day daily visits series, and minimum recent daily traction.
2. **Sustained Growth & Active Momentum**: Combines a 14-day Theil-Sen log-linear trend slope with week-2 and 5-day tail slope checks (filtering out peaked/fading games), median week-2/week-1 ratio, last-3-days vs. earlier median lift, and week-2 consistency.
3. **Spike Penalty**: Penalizes isolated single-day spikes (high peak-to-second-best and peak-to-median ratios, high single-day share, or post-spike collapse).
4. **30-Day Headroom Projection**: Projects 30-day cumulative visits from a spike-resistant base rate and damped growth rate toward the 100k target.
5. **Engagement & Freshness**: Incorporates favorites-to-visits ratio, average session length, and days since release.

## Determinism

Pure Python 3.13 standard library only. No network access, no external files, no wall-clock dependence, and no randomness. Ties are broken deterministically by score descending, then game ID ascending.
