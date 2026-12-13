"""Search the public openFDA enforcement reports and merge by report date."""

import asyncio
import re
from datetime import date
from urllib.parse import urlencode

import httpx

CATEGORIES = ["food", "drug", "device"]
CLASSES = ["Class I", "Class II", "Class III"]
STATUSES = ["Ongoing", "Completed", "Terminated"]
STATES = {
    "AL",
    "AK",
    "AZ",
    "AR",
    "CA",
    "CO",
    "CT",
    "DE",
    "FL",
    "GA",
    "HI",
    "ID",
    "IL",
    "IN",
    "IA",
    "KS",
    "KY",
    "LA",
    "ME",
    "MD",
    "MA",
    "MI",
    "MN",
    "MS",
    "MO",
    "MT",
    "NE",
    "NV",
    "NH",
    "NJ",
    "NM",
    "NY",
    "NC",
    "ND",
    "OH",
    "OK",
    "OR",
    "PA",
    "RI",
    "SC",
    "SD",
    "TN",
    "TX",
    "UT",
    "VT",
    "VA",
    "WA",
    "WV",
    "WI",
    "WY",
    "DC",
    "PR",
    "VI",
    "AS",
    "GU",
    "MP",
}
TEXT = [
    "recall_number",
    "event_id",
    "classification",
    "status",
    "recalling_firm",
    "city",
    "state",
    "country",
    "product_description",
    "reason_for_recall",
    "code_info",
    "product_quantity",
    "distribution_pattern",
    "voluntary_mandated",
    "initial_firm_notification",
]
DATES = [
    "report_date",
    "recall_initiation_date",
    "center_classification_date",
    "termination_date",
]


def parse_input(data):
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise TypeError("Expected an input object")
    limit = data.get("maxResults", 25)
    if type(limit) is not int or not 1 <= limit <= 500:
        raise ValueError("maxResults must be an integer from 1 to 500")
    categories = data.get("categories", CATEGORIES)
    classes = data.get("classifications", [])
    for key, values, allowed in [
        ("categories", categories, CATEGORIES),
        ("classifications", classes, CLASSES),
    ]:
        if not isinstance(values, list) or any(v not in allowed for v in values):
            raise ValueError(f"{key} must be an array containing only {allowed}")
    if not categories:
        raise ValueError("Select at least one category")
    terms = []
    if classes:
        terms.append(
            "("
            + " OR ".join(f'classification.exact:"{v}"' for v in dict.fromkeys(classes))
            + ")"
        )
    if "status" in data:
        if data["status"] not in STATUSES:
            raise ValueError(f"status must be one of {STATUSES}")
        terms.append(f'status:"{data["status"]}"')
    if "state" in data:
        state = data["state"]
        if not isinstance(state, str) or state.upper() not in STATES:
            raise ValueError("Use a two-letter US state code")
        terms.append(f'state:"{state.upper()}"')
    query = data.get("query", "")
    if not isinstance(query, str) or len(query) > 200 or not query.isprintable():
        raise ValueError("Use up to 200 printable characters for query")
    if query.strip():
        phrase = query.strip().replace("\\", "\\\\").replace('"', '\\"')
        terms.append(
            "("
            + " OR ".join(
                f'{key}:"{phrase}"'
                for key in [
                    "product_description",
                    "reason_for_recall",
                    "recalling_firm",
                ]
            )
            + ")"
        )
    bounds = []
    for key, default in [
        ("reportDateAfter", "00010101"),
        ("reportDateBefore", "99991231"),
    ]:
        if key not in data:
            bounds.append(default)
            continue
        value = data[key]
        if not isinstance(value, str) or not re.fullmatch(
            "[0-9]{4}-[0-9]{2}-[0-9]{2}", value
        ):
            raise ValueError(f"{key} must use YYYY-MM-DD")
        bounds.append(date.fromisoformat(value).isoformat().replace("-", ""))
    if bounds[0] > bounds[1]:
        raise ValueError("Reversed report date range")
    if "reportDateAfter" in data or "reportDateBefore" in data:
        terms.append(f"report_date:[{bounds[0]} TO {bounds[1]}]")
    return list(dict.fromkeys(categories)), limit, " AND ".join(terms)


def endpoint(category):
    return f"https://api.fda.gov/{category}/enforcement.json"


def normalize(category, raw):
    row = {"category": category, **{k: raw.get(k) or None for k in TEXT}}
    for key in DATES:
        try:
            row[key] = date.fromisoformat(raw[key]).isoformat()
        except (TypeError, KeyError, ValueError):
            row[key] = None
    row["source_url"] = (
        endpoint(category)
        + "?"
        + urlencode({"search": f'recall_number:"{row["recall_number"]}"'})
    )
    return row


async def page(client, category, params):
    for attempt in range(4):
        delay = 2**attempt
        try:
            response = await client.get(endpoint(category), params=params)
        except httpx.TransportError:
            if attempt == 3:
                raise
        else:
            if response.status_code == 404:
                error = response.json().get("error", {})
                if error.get("message", "").lower().startswith("no matches found"):
                    return [], 0
            if attempt == 3 or (
                response.status_code != 429 and response.status_code < 500
            ):
                response.raise_for_status()
                body = response.json()
                return body["results"], body["meta"]["results"]["total"]
            retry = response.headers.get("Retry-After", "")
            if retry.isdigit():
                delay = max(delay, min(60, int(retry)))
        await asyncio.sleep(delay)


async def search(data, *, transport=None):
    categories, limit, expression = parse_input(data)
    rows = {}
    async with httpx.AsyncClient(
        transport=transport,
        timeout=30,
        headers={
            "User-Agent": "RannyX-RecallMonitor/1.0 (openFDA enforcement reports)"
        },
    ) as client:
        for category in categories:
            skip = count = 0
            while count < limit:
                params = {
                    "sort": "report_date:desc",
                    "limit": min(100, limit - count),
                    "skip": skip,
                }
                if expression:
                    params["search"] = expression
                records, total = await page(client, category, params)
                for raw in records:
                    key = (category, raw["recall_number"], raw["event_id"])
                    if key not in rows:
                        rows[key] = normalize(category, raw)
                        count += 1
                skip += len(records)
                if not records or skip >= total:
                    break
    return sorted(
        rows.values(), key=lambda row: row["report_date"] or "", reverse=True
    )[:limit]
