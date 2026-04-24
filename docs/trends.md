# Trends

The trends module detects unusual activity spikes by comparing current velocity against baselines.

## Overview

Trends are tracked across multiple dimensions:
- **Region**: Geographic area (us, eu, asia, etc.)
- **Topic**: Subject (conflict, politics, etc.)
- **Source**: Individual sources

## Baseline Calculation

- Moving average of last 7 days
- Updated hourly
- Per scope/key combination

## Velocity Detection

```
multiplier = current_count / baseline

Level thresholds:
- baseline: multiplier < 1.5
- elevated: 1.5 ≤ multiplier < 3.0
- high: 3.0 ≤ multiplier < 5.0
- critical: multiplier ≥ 5.0
```

## Usage

```python
from news_pulse.trends.service import TrendDetectionService

service = TrendDetectionService(session)

# Detect trends for new articles
service.detect_for_articles(article_ids)

# Get current trends
trends = service.get_active_trends(scope="region")
```

## Trend Snapshot Model

| Field | Type | Description |
|-------|------|-------------|
| `scope` | str | Dimension (region, topic, source) |
| `key` | str | Specific value (us, conflict, etc.) |
| `count` | int | Items in window |
| `baseline` | float | Expected count |
| `multiplier` | float | Velocity factor |
| `level` | str | baseline/elevated/high/critical |
| `window_minutes` | int | Detection window |

## Trend Flow

1. Cluster scored
2. Extract region, topics, source
3. Increment counters for window
4. Compare to baseline
5. If multiplier > threshold, create TrendSnapshot
6. AlertRuleEngine evaluates for alerts