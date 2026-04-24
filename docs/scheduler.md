# Scheduler

The scheduler module manages fetch timing with timeline-based scheduling.
Scheduled news digests use a separate cron evaluator described in
[Digests](digests.md).

## Timeline Scheduler

Templates define active periods:

### Templates

| Template | Description |
|----------|-------------|
| `always-on` | 24/7 active |
| `office-hours` | 9am-5pm weekdays |
| `morning-evening` | 6-9am, 5-8pm |
| `crisis-mode` | 24/7 with max frequency |

### Periods

```
morning:    06:00 - 09:00
afternoon:  12:00 - 14:00  
evening:    17:00 - 20:00
night:      22:00 - 05:00
```

## Fetch Tiers

| Tier | Cadence | Priority |
|------|---------|----------|
| T1 | Every 15 min | Breaking news |
| T2 | Every 60 min | Regular sources |
| T3 | Every 4 hours | Background |

## Usage

```python
from news_pulse.db.models import FetchTier
from news_pulse.scheduler.timeline import get_scheduler

scheduler = get_scheduler("office-hours", active_tiers=[FetchTier.T1, FetchTier.T2])
resolved = scheduler.resolve()

if resolved.collect:
    print(resolved.period_key)
```

## Key Features

- **Period detection**: Automatically determines current period
- **Template overlap detection**: Validates no conflicting periods
- **Once-per-period keys**: Prevents duplicate fetches within period
- **Tier filtering**: Active tiers configurable per template
