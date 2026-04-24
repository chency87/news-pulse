# Scoring

The scoring module calculates OSINT quality scores for articles and clusters.

## Score Factors

| Factor | Weight | Description |
|--------|--------|-------------|
| Source Confidence | 30% | Source trust score (0-100) |
| Verification Status | 20% | Unverified → Confirmed |
| Source Diversity | 20% | Multiple source types |
| Recency | 15% | Freshness decay |
| Topic Relevance | 15% | Security/conflict relevance |

## Usage

```python
from news_pulse.scoring.service import ScoringService

service = ScoringService(session)
service.score_cluster(cluster_id)
```

## Score Model

| Field | Type |
|-------|------|
| `target_type` | str (article, cluster) |
| `target_id` | UUID |
| `source_quality` | float |
| `verification_score` | float |
| `diversity_score` | float |
| `recency_score` | float |
| `topic_score` | float |
| `final_score` | float (0-100) |

## Scoring Pipeline

1. Cluster updated
2. Calculate each factor
3. Apply weights
4. Final score = weighted sum
5. Persist OSINTScore record