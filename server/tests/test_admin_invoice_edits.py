"""Admin corrections to earlier invoice periods (§3.8).

Staff may only move the newest period, which shifts every later one. An admin may also
correct an earlier period, paid or due, in place: later invoices keep their dates, and
an end that runs into the next invoice is reported (409) and saved only once the admin
confirms with allow_overlap.
"""

from datetime import date, timedelta

from tests.conftest import create_client_rec, create_service


async def _setup(client, headers, sku):
    """A monthly subscription from May 2026 with its invoices generated to today."""
    svc = await create_service(client, headers, sku=sku, rate="3000")
    rec = await create_client_rec(client, headers)
    res = await client.post(
        f"/api/clients/{rec['id']}/subscriptions",
        json={"service_id": svc["id"], "start_date": "2026-05-01"},
        headers=headers,
    )
    assert res.status_code == 201, res.text
    await client.post("/api/invoices/generate-missing", json={}, headers=headers)
    return rec


async def _invoices(client, headers):
    res = await client.get("/api/invoices", headers=headers)
    return sorted(
        (i for i in res.json()["items"] if i["status"] != "void"),
        key=lambda i: i["period_start"],
    )


async def _periods(client, headers):
    return [(i["period_start"], i["period_end"]) for i in await _invoices(client, headers)]


async def test_admin_sees_every_period_as_adjustable(client, headers_a):
    await _setup(client, headers_a, "ADM-1")
    issued = await _invoices(client, headers_a)
    assert len(issued) > 2
    assert all(i["can_adjust_period"] for i in issued)
    # Each one names the invoice after it, so the UI can warn before an overlap.
    assert issued[0]["next_period_start"] == issued[1]["period_start"]
    assert issued[0]["next_invoice_number"] == issued[1]["number"]
    assert issued[-1]["next_period_start"] is None


async def test_overlap_is_reported_then_saved_on_confirmation(client, headers_a):
    await _setup(client, headers_a, "ADM-2")
    first, second = (await _invoices(client, headers_a))[:2]
    await client.patch(
        f"/api/invoices/{first['id']}", json={"status": "paid"}, headers=headers_a
    )
    before = await _periods(client, headers_a)
    into_next = str(date.fromisoformat(second["period_start"]) + timedelta(days=4))

    res = await client.patch(
        f"/api/invoices/{first['id']}", json={"period_end": into_next}, headers=headers_a
    )
    assert res.status_code == 409
    detail = res.json()["detail"]
    assert second["number"] in detail
    assert "5 days" in detail
    # Nothing changed yet.
    assert await _periods(client, headers_a) == before

    res = await client.patch(
        f"/api/invoices/{first['id']}",
        json={"period_end": into_next, "allow_overlap": True},
        headers=headers_a,
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["period_end"] == into_next
    assert body["status"] == "paid"
    assert body["amount"] == first["amount"]

    # Later invoices keep their dates, and generation neither shifts nor duplicates.
    after = await _periods(client, headers_a)
    assert after[1:] == before[1:]
    res = await client.post("/api/invoices/generate-missing", json={}, headers=headers_a)
    assert res.json()["created"] == 0


async def test_correction_without_overlap_needs_no_confirmation(client, headers_a):
    await _setup(client, headers_a, "ADM-3")
    first = (await _invoices(client, headers_a))[0]
    earlier = str(date.fromisoformat(first["period_end"]) - timedelta(days=5))

    res = await client.patch(
        f"/api/invoices/{first['id']}", json={"period_end": earlier}, headers=headers_a
    )
    assert res.status_code == 200, res.text
    # A correction, not a shift: it doesn't become the billing anchor.
    assert res.json()["period_end_adjusted"] is False
    res = await client.post("/api/invoices/generate-missing", json={}, headers=headers_a)
    assert res.json()["created"] == 0


async def test_correcting_an_extended_period_keeps_the_chain_anchored(client, headers_a):
    """An invoice extended while it was the newest anchors the periods after it. A later
    admin correction to it must not move that anchor."""
    rec = await _setup(client, headers_a, "ADM-4")
    latest = (await _invoices(client, headers_a))[-1]
    extended = date.fromisoformat(latest["period_end"]) + timedelta(days=10)
    res = await client.patch(
        f"/api/invoices/{latest['id']}", json={"period_end": str(extended)}, headers=headers_a
    )
    assert res.status_code == 200, res.text
    res = await client.post(
        f"/api/clients/{rec['id']}/invoices/advance", json={"periods": 2}, headers=headers_a
    )
    assert res.json()["created"] == 2
    chain = await _periods(client, headers_a)
    assert chain[-2][0] == str(extended + timedelta(days=1))

    # Now correct the extended (no longer newest) invoice back by a few days.
    res = await client.patch(
        f"/api/invoices/{latest['id']}",
        json={"period_end": str(extended - timedelta(days=3))},
        headers=headers_a,
    )
    assert res.status_code == 200, res.text

    # Periods after it are untouched, and the next advance continues the same chain.
    after = await _periods(client, headers_a)
    assert after[-2:] == chain[-2:]
    res = await client.post(
        f"/api/clients/{rec['id']}/invoices/advance", json={"periods": 1}, headers=headers_a
    )
    assert res.json()["created"] == 1
    newest = (await _periods(client, headers_a))[-1]
    assert newest[0] == str(date.fromisoformat(chain[-1][1]) + timedelta(days=1))


async def test_admin_cannot_end_a_period_before_it_starts(client, headers_a):
    await _setup(client, headers_a, "ADM-5")
    first = (await _invoices(client, headers_a))[0]
    res = await client.patch(
        f"/api/invoices/{first['id']}",
        json={"period_end": "2026-04-01", "allow_overlap": True},
        headers=headers_a,
    )
    assert res.status_code == 422
