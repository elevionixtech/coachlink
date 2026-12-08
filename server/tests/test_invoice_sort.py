"""Ordering the invoice list by issue date, payment date, period covered or number."""

from tests.conftest import create_client_rec


async def _adhoc(client, headers, client_id, issue_date):
    body = {
        "client_id": client_id,
        "description": "Workshop",
        "amount": "1000",
        "issue_date": issue_date,
    }
    res = await client.post("/api/invoices", json=body, headers=headers)
    assert res.status_code == 201, res.text
    return res.json()


async def _pay(client, headers, inv, payment_date):
    res = await client.patch(
        f"/api/invoices/{inv['id']}",
        json={"status": "paid", "payment_date": payment_date, "payment_method": "Cash"},
        headers=headers,
    )
    assert res.status_code == 200, res.text


async def _ids(client, headers, **params):
    res = await client.get("/api/invoices", params=params, headers=headers)
    assert res.status_code == 200, res.text
    return [i["id"] for i in res.json()["items"]]


async def _three(client, headers):
    rec = await create_client_rec(client, headers)
    a = await _adhoc(client, headers, rec["id"], "2026-07-01")
    b = await _adhoc(client, headers, rec["id"], "2026-08-01")
    c = await _adhoc(client, headers, rec["id"], "2026-09-01")
    # Paid out of issue order: c first, then a; b stays unpaid.
    await _pay(client, headers, c, "2026-09-05")
    await _pay(client, headers, a, "2026-10-10")
    return a, b, c


async def test_default_is_newest_issued_first(client, headers_a):
    a, b, c = await _three(client, headers_a)
    assert await _ids(client, headers_a) == [c["id"], b["id"], a["id"]]


async def test_sort_by_payment_date_puts_unpaid_last(client, headers_a):
    a, b, c = await _three(client, headers_a)
    assert await _ids(client, headers_a, sort="paid") == [a["id"], c["id"], b["id"]]
    assert await _ids(client, headers_a, sort="paid", order="asc") == [
        c["id"],
        a["id"],
        b["id"],
    ]


async def test_sort_by_covers_uses_period_start(client, headers_a):
    a, b, c = await _three(client, headers_a)
    # Ad-hoc invoices cover their issue date.
    assert await _ids(client, headers_a, sort="covers", order="asc") == [
        a["id"],
        b["id"],
        c["id"],
    ]


async def test_sort_by_number(client, headers_a):
    a, b, c = await _three(client, headers_a)
    by_number = sorted([a, b, c], key=lambda i: i["number"])
    assert await _ids(client, headers_a, sort="number", order="asc") == [
        i["id"] for i in by_number
    ]


async def test_unknown_sort_is_rejected(client, headers_a):
    res = await client.get("/api/invoices", params={"sort": "amount"}, headers=headers_a)
    assert res.status_code == 422
