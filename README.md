# OpenFDA Food, Drug & Device Recall Monitor

**[Run Live on Apify Store](https://apify.com/rannyx/openfda-recall-monitor)**

[apify_monitor_client.py](https://gist.github.com/rxlee123/dc73348be760a32b989b89b13afc5f38) — zero-dependency diff alerts for all five live monitors.

Use the [Apify PPE cost calculator](https://rxlee123.github.io/tools/apify-ppe-roi-calculator.html) to estimate monthly fees from recall records per run and your schedule.

Search official US FDA food, drug and medical-device enforcement reports, returning clean structured records for supply-chain QA, retail checks, compliance research and AI-agent workflows. No FDA API key, account or scraping is required.

## Input example

```json
{
  "categories": ["food", "drug"],
  "classifications": ["Class I"],
  "maxResults": 10
}
```

| Input | Meaning |
|---|---|
| `categories` | Nonempty array: `food`, `drug`, `device`. Default all three. |
| `query` | Optional literal phrase (up to 200 characters) matching product description, recall reason **or** recalling firm. Not raw API query syntax. |
| `classifications` | Optional array of `Class I`, `Class II`, `Class III`; OR within the array. |
| `status` | Optional `Ongoing`, `Completed`, `Terminated`. |
| `state` | Optional two-letter US state/territory of the **recalling firm**, not distribution area. |
| `reportDateAfter`, `reportDateBefore` | Inclusive report-date bounds, `YYYY-MM-DD`. One-sided ranges allowed. |
| `maxResults` | Combined output cap, 1–500; default 25. |

Different filters combine with AND. Each selected category is queried, up to the combined cap per category, and results are merged newest-report-first. Equal-date ties preserve category/input order; selecting multiple categories does **not** guarantee each category appears in the capped output. Duplicate category selections are ignored. Recall identity is `(category, recall_number, event_id)`. This is a snapshot search, not a persistent alerting service: use Apify schedules/webhooks for repeated monitoring and deduplicate across runs downstream.

## Output

One record per recall, with snake_case keys:

- `category`, `recall_number`, `event_id`, `classification`, `status`
- `recalling_firm`, `city`, `state`, `country`
- `product_description`, `reason_for_recall`, `code_info`, `product_quantity`, `distribution_pattern`
- `voluntary_mandated`, `initial_firm_notification`
- `report_date`, `recall_initiation_date`, `center_classification_date`, `termination_date` (ISO dates; unavailable dates are null)
- `source_url` (official FDA API query for that recall)

Download JSON, CSV or Excel from the Apify dataset. Source endpoints:

- https://api.fda.gov/food/enforcement.json
- https://api.fda.gov/drug/enforcement.json
- https://api.fda.gov/device/enforcement.json

## Reliability and limits

Pagination uses `skip`/`limit`, up to 100 records per request. Requests use a 30-second timeout. HTTP 429, 5xx and transport failures retry up to three times after the initial request, with exponential backoff (numeric Retry-After honored up to 60 seconds). FDA's explicit `404 No matches found` becomes an empty category; other errors fail the run rather than silently producing incomplete results. Unauthenticated FDA limits apply; keep scheduled frequency modest. No bypasses or proxies are used.

FDA data may lag announcements or change after ingestion. Check the [openFDA terms](https://open.fda.gov/terms/) and [license](https://open.fda.gov/license/). This project is not affiliated with FDA. **Do not rely on openFDA to make decisions regarding medical care**; validate relevant recalls directly with FDA and the manufacturer. Results are not legal or medical advice.

## Pricing

The Apify Store price is **$0.003 per returned recall** (`recall-found`). Check the Store listing for current rates rather than the local pricing file. Charging activates only on Apify when the active pricing model is `PAY_PER_EVENT`; otherwise every result is pushed without a charge call. A capped PPE run stops before returning uncharged records. Idempotency keys include the recall category, number and event ID. Ordinary platform execution costs may apply separately under your plan. No claim is made of free platform compute.

## Run locally

Requires Python 3.12 or newer.

```bash
python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
python -m pytest -q
# Optional Apify local storage input: storage/key_value_stores/default/INPUT.json
python -m src.main
```

```bash
docker build -t openfda-recall-monitor .
docker run --rm openfda-recall-monitor
```

MIT licensed source. No API tokens are included or required for local FDA queries.


Project site: https://rxlee123.github.io/
