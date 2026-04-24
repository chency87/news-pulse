# News Pulse Documentation

## Overview

- [Architecture](architecture.md) - System design and data flow
- [Repository Layout](repository-layout.md) - Current package structure

## Core Modules

- [Connectors](connectors.md) - Source fetching (RSS, web, API, social)
- [Ingestion](ingestion.md) - Source management and persistence
- [Enrichment](enrichment.md) - Metadata, entities, summaries
- [Prefilter](prefilter.md) - Pre-LLM field grouping and duplicate suppression
- [Clustering](clustering.md) - Article grouping
- [Scoring](scoring.md) - OSINT quality scores
- [Trends](trends.md) - Velocity-based trend detection
- [Alerts](alerts.md) - Rule evaluation and notifications
- [Digests](digests.md) - Scheduled non-emergency summaries
- [Push Policy](push-policy.md) - Breaking, emergency, monitor, and audience rules
- [Decision Visibility](decisions.md) - Enrichment and push decision ledgers
- [AI](ai.md) - LLM integration

## Infrastructure

- [Broker](broker.md) - ZeroMQ events and Redis state
- [Pipeline](pipeline.md) - Event workers and DLQ
- [Scheduler](scheduler.md) - Fetch timing

## Interfaces

- [REST API](api.md) - HTTP endpoints
- [Dashboard](dashboard.md) - Operator webpage
- [CLI](cli.md) - Operator commands

## Topics

- [Configuration](configuration.md) - Settings reference
- [Rule Examples](rule-examples.md) - Profile-based rule templates
- [Deployment](deployment.md) - Production setup

## Rendering Docs

```bash
uv run mkdocs build --strict
uv run mkdocs serve
```
