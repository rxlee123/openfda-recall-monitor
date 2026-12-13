import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call

import httpx
import pytest

from src.main import publish
from src.recalls import CATEGORIES, CLASSES, STATUSES, normalize, parse_input, search


@pytest.mark.parametrize("data", [None, {}])
def test_defaults(data):
    assert parse_input(data) == (CATEGORIES, 25, "")


@pytest.mark.parametrize(
    "key,values",
    [
        ("categories", [[], None, ["other"], ["food", 1], "food"]),
        ("classifications", ["Class I", ["I"], [None], ["Class IV"]]),
        ("status", ["Active", "ongoing", 1]),
        ("state", ["XX", "California", "C", 12, None]),
        ("query", [None, 3, "a" * 201, "x\ny"]),
        ("maxResults", [0, -1, 501, 2.5, True, "10"]),
        ("reportDateAfter", ["2024-02-30", "20240101", "2024-1-11", 12]),
        ("reportDateBefore", ["2023-02-29", None, ""]),
    ],
)
def test_invalid(key, values):
    for v in values:
        with pytest.raises(ValueError):
            parse_input({key: v})


@pytest.mark.parametrize("limit", [1, 25, 500])
def test_limits(limit):
    assert parse_input({"maxResults": limit})[1] == limit


@pytest.mark.parametrize("cat", CATEGORIES)
def test_categories(cat):
    assert parse_input({"categories": [cat, cat]})[0] == [cat]


@pytest.mark.parametrize("status", STATUSES)
def test_status(status):
    assert parse_input({"status": status})[2] == f'status:"{status}"'


@pytest.mark.parametrize("severity", CLASSES)
def test_class(severity):
    assert (
        parse_input({"classifications": [severity]})[2]
        == f'(classification.exact:"{severity}")'
    )


def test_combined():
    assert (
        parse_input(
            {
                "state": "ca",
                "classifications": ["Class I", "Class III"],
                "query": " ice cream ",
            }
        )[2]
        == '(classification.exact:"Class I" OR classification.exact:"Class III") AND state:"CA" AND (product_description:"ice cream" OR reason_for_recall:"ice cream" OR recalling_firm:"ice cream")'
    )


def test_escape():
    assert r"a\"b\\c" in parse_input({"query": 'a"b\\c'})[2]


@pytest.mark.parametrize(
    "inputs,expected",
    [
        ({"reportDateAfter": "2024-02-29"}, "20240229 TO 99991231"),
        ({"reportDateBefore": "2025-01-02"}, "00010101 TO 20250102"),
        (
            {"reportDateAfter": "2023-01-01", "reportDateBefore": "2023-01-01"},
            "20230101 TO 20230101",
        ),
    ],
)
def test_range(inputs, expected):
    assert parse_input(inputs)[2] == f"report_date:[{expected}]"


def test_reversed():
    with pytest.raises(ValueError):
        parse_input({"reportDateAfter": "2024-01-01", "reportDateBefore": "2023-12-31"})


def raw(n, day="20250101", event="1"):
    return {"recall_number": f"R-{n}", "event_id": event, "report_date": day}


def ok(rows, total=None):
    return httpx.Response(
        200,
        json={
            "results": rows,
            "meta": {"results": {"total": len(rows) if total is None else total}},
        },
    )


def run(handler, **kwargs):
    return asyncio.run(
        search(
            {"categories": ["food"], **kwargs}, transport=httpx.MockTransport(handler)
        )
    )


def empty():
    return httpx.Response(
        404, json={"error": {"code": "NOT_FOUND", "message": "No matches found!"}}
    )


def test_empty():
    assert run(lambda req: empty()) == []


def test_missing_category():
    rows = run(
        lambda req: empty() if "/food/" in req.url.path else ok([raw(1)]),
        categories=["food", "device"],
    )
    assert [r["category"] for r in rows] == ["device"]


@pytest.mark.parametrize("code", [400, 403, 404])
def test_failures(code):
    with pytest.raises(httpx.HTTPStatusError):
        run(
            lambda req: httpx.Response(
                code, json={"error": {"message": "Not an endpoint"}}
            )
        )


@pytest.mark.parametrize("code", [429, 500, 502, 503, 504, "timeout"])
def test_retry(monkeypatch, code):
    sleep = AsyncMock()
    monkeypatch.setattr(asyncio, "sleep", sleep)
    calls = []

    def handler(req):
        calls.append(req)
        if len(calls) == 3:
            return ok([raw(1)])
        if code == "timeout":
            raise httpx.ReadTimeout("timeout")
        return httpx.Response(code)

    assert len(run(handler)) == 1
    assert sleep.await_args_list == [call(1), call(2)]


def test_exhausted(monkeypatch):
    sleep = AsyncMock()
    monkeypatch.setattr(asyncio, "sleep", sleep)
    with pytest.raises(httpx.HTTPStatusError):
        run(lambda req: httpx.Response(429, headers={"Retry-After": "8"}))
    assert sleep.await_args_list == [call(8)] * 3


def test_pagination():
    calls = []

    def handler(req):
        assert "RecallMonitor" in req.headers["User-Agent"]
        assert req.url.params["search"] == 'state:"NY"'
        skip = int(req.url.params["skip"])
        limit = int(req.url.params["limit"])
        calls.append((skip, limit))
        return ok([raw(i) for i in range(skip, skip + limit)], 500)

    assert len(run(handler, maxResults=225, state="NY")) == 225
    assert calls == [(0, 100), (100, 100), (200, 25)]


def test_dedup():
    def handler(req):
        return ok(
            [raw(1), raw(1)] if req.url.params["skip"] == "0" else [raw(1, event="2")],
            3,
        )

    assert [r["event_id"] for r in run(handler, maxResults=2)] == ["1", "2"]


def test_global_sort():
    rows = run(
        lambda req: ok(
            [raw(1, "20251231" if "/drug/" in req.url.path else "20250101")]
        ),
        categories=CATEGORIES,
        maxResults=2,
    )
    assert [r["category"] for r in rows] == ["drug", "food"]


def test_schema():
    row = normalize("drug", raw(2))
    assert row["report_date"] == "2025-01-01" and row["termination_date"] is None
    assert row["source_url"].startswith("https://api.fda.gov/drug/enforcement.json?")
    schema = json.loads(Path(".actor/dataset_schema.json").read_text())
    assert set(row) == set(schema["views"]["recalls"]["transformation"]["fields"])


def actor(home=True, model="PAY_PER_EVENT"):
    a = Mock()
    a.is_at_home.return_value = home
    a.get_charging_manager.return_value.get_pricing_info.return_value.pricing_model = (
        model
    )
    a.push_data = AsyncMock()
    a.charge = AsyncMock()
    return a


ROWS = [normalize("drug", raw(i)) for i in range(3)]


@pytest.mark.parametrize(
    "home,model",
    [(False, "PAY_PER_EVENT"), (True, None), (True, "FREE"), (True, "PAY_PER_RESULT")],
)
def test_bypass(home, model):
    a = actor(home, model)
    assert asyncio.run(publish(a, ROWS)) == 3
    a.charge.assert_not_awaited()
    a.push_data.assert_awaited_once_with(ROWS)


@pytest.mark.parametrize(
    "charged,capped,count", [(0, False, 0), (1, True, 1), (1, False, 3)]
)
def test_charge(charged, capped, count):
    a = actor()
    a.charge.return_value = SimpleNamespace(
        charged_count=charged, event_charge_limit_reached=capped
    )
    assert asyncio.run(publish(a, ROWS)) == count
    assert a.push_data.await_args_list == [call(row) for row in ROWS[:count]]
    assert a.charge.await_args_list == [
        call("recall-found", count=1, idempotency_key=f"drug-R-{i}-1")
        for i in range(max(1, count))
    ]


def test_no_rows():
    a = actor()
    assert asyncio.run(publish(a, [])) == 0
    a.charge.assert_not_awaited()
    a.push_data.assert_not_awaited()
