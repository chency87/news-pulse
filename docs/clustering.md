# Clustering

The clustering module groups related articles into stories for unified tracking and scoring.

## Overview

Articles are clustered by:
1. **Canonical URL**: Same external URL = same story
2. **Prefilter duplicate links**: Articles marked as duplicates join the representative article's cluster

## Usage

```python
from news_pulse.clustering.service import ClusteringService

service = ClusteringService(session)

# Cluster a single article
cluster_id = service.cluster_article(article_id)
```

## Cluster Model

| Field | Type | Description |
|-------|------|-------------|
| `title` | str | Representative title (most recent) |
| `summary` | str | Representative summary |
| `topics` | list[str] | Combined topics from articles |
| `severity` | str | Highest severity among articles |
| `confidence` | float | 0-1 based on source diversity |
| `source_count` | int | Unique sources in cluster |
| `source_diversity` | int | Unique source types |

## Merging Behavior

```
Article Added → Check canonical_url match
                    │
        ┌───────────┴───────────┐
        ▼                       ▼
   Match found            No match
        │                       │
        ▼                       ▼
   Add to existing     Check prefilter duplicate link
                            │
                    ┌───────┴───────┐
                    ▼               ▼
               Duplicate        Not duplicate
                    │               │
                    ▼               ▼
               Merge into    Create new
               existing       cluster
```

## Clustering Pipeline

1. Article enriched
2. Check for existing cluster by canonical_url
3. If found, merge and update cluster metadata
4. If not, check for a prefilter duplicate link
5. Update cluster: title, summary, topics, severity, confidence
