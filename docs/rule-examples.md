# Rule Examples

The repository includes a profile-based example rule file:

```bash
news_pulse_rules.example.toml
```

Use it as a template. Copy only the blocks you need into
`news_pulse_rules.toml`, replace placeholder destinations such as
`FINANCE_KEY`, then run:

```bash
uv run news-pulse start
```

## Delivery Path Today

For end-to-end delivery today:

- Use `[[rules]]` for immediate WeCom/webhook/Slack/Telegram pushes.
- Use `[[digests]]` for scheduled summary pushes.
- Use `[[audiences]]` as reusable channel groups for future/policy rules.
- Treat `[[push_rules]]` as dry-run/explanation policy examples until the push
  policy layer is explicitly connected to live delivery.

## Included Profiles

The example file contains:

- Finance desk rules for economy/markets clusters, economy trend spikes, and a
  weekday morning brief.
- High-tech rules for technology/AI/cybersecurity clusters, AI trend spikes,
  and a weekday evening brief.
- War/security rules for conflict/security clusters, conflict and regional
  trend spikes, and a six-hour shift brief.

## Recommended Starting Point

If you want messages in WeCom quickly, start with one profile:

1. Copy that profile's `[[rules]]` and `[[digests]]` blocks.
2. Replace the example WeCom webhook URL with your real robot webhook.
3. Set `target_language = "zh-CN"` or another target language on delivery
   channels when the delivered title/summary should be translated.
4. Keep suppression windows enabled to avoid repeated pushes.
5. Run `uv run news-pulse start`.
6. Use the dashboard and `/decisions/*` APIs for debugging if expected pushes do
   not appear.

## Validation

Before starting the full system, you can validate a candidate rule file:

```bash
uv run news-pulse rules-validate --path news_pulse_rules.example.toml
```

The checked-in example validates against the current rule parser.
