# DeepSeek cost estimate (M1, gate G1)

Measured on 2026-12-07 from a real 20-posting run (`python -m pipeline extract --source wuzzuf --limit 20`).
Every API call is logged in the `llm_usage` table; these numbers are `SUM`s over it.

## What the sample cost

| | Value |
| --- | --- |
| Postings | 20 Wuzzuf target postings (19 extracted, 1 `needs_review`) |
| API calls | 22 (2 were retries after a failed check) |
| Prompt tokens | 31,809 (17,536 cache hit, 14,273 cache miss) |
| Completion tokens | 1,914 (the model returns line numbers only, so output is small) |
| Cost | **$0.0067**, about **$0.00033 per posting** |
| Worst case per posting | $0.00059 (no cache hits, peak price) |

The sample is representative on length: 2,441 characters per description on average, against 2,514 for
all Wuzzuf target postings.

## Projection for all target postings

| Scope | Postings to send | At the sample's rate | Worst case |
| --- | --- | --- | --- |
| Wuzzuf target postings still to extract (≈4,900 open × 6.5% target, minus 28 done) | ≈290 | **$0.10** | $0.17 |
| CIB target postings still to extract (2 `needs_review`) | 2 | <$0.01 | <$0.01 |
| **Total for current sources** | **≈292** | **≈$0.10** | **≈$0.18** |
| For scale: every open Wuzzuf posting, if the filter were dropped | ≈4,900 | $1.65 | $2.90 |

Recommended budget for the M3 bulk run: **$0.50** (about 3× the worst case, to cover `--retry-review`
re-runs and a second spot-check round). Spent so far: $0.0067 of $5.00.

## Assumptions

- Prices: DeepSeek Flash PEAK rates from https://api-docs.deepseek.com/quick_start/pricing (Dec 2026), in USD per
  1M tokens: input cache hit $0.006, cache miss $0.30, output $1.20. Off-peak (all weekend, and weekdays outside
  01:00-04:00 and 06:00-10:00 UTC) is half. The code counts spend at peak prices, so the logged figure is an upper bound.
- The code now uses the model name `deepseek-flash`. The legacy name `deepseek-v4-flash` was already served by the
  same Flash model at the Flash price, so the sample's numbers still hold.
- Target share: 46 of the 710 Wuzzuf postings collected so far (6.5%) are target. That comes from the first
  700 URLs in the sitemap, which may not be a random sample.
- Wuzzuf has ≈4,900 open postings (sitemap count on 2026-12-06). Postings that are already extracted are never
  sent again, so a later daily run only pays for new target postings (a few cents a month).
- The M2 sources (Forasna and others) are not included; their size is unknown until they are built. With the
  same prompt size, each 1,000 target postings adds about $0.35 ($0.60 worst case).
- Retries: the sample needed 1.1 calls per posting. This is already included in the per-posting rate.
