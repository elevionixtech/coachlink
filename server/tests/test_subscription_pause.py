"""Pausing a subscription (§3.7): open-ended, no bills while paused, billing restarts
from the resume date, and the client keeps their batch seat."""

from datetime import date, timedelta

from tests.conftest import (
    create_batch,
    create_client_rec,
    create_instructor,
    create_location,
    create_service,
)

TODAY = date.today()


async def _setup(client, headers, sku, start=None):
    """A monthly subscription that started ~6 months ago, billed up to today."""
    svc = await create_service(client, headers, sku=sku, rate="3000")
    rec = await create_client_rec(client, headers)
    res = await client.post(
        f"/api/clients/{rec['id']}/subscriptions",
        json={"service_id": svc["id"], "start_date": str(start or TODAY - timedelta(days=180))},
        headers=headers,
    )
    assert res.status_code == 201, res.text
    await client.post("/api/invoices/generate-missing", json={}, headers=headers)
    return svc, rec, res.json()


async def _invoices(client, headers, client_id):
    res = await client.get(f"/api/clients/{client_id}/invoices", headers=headers)
    return sorted(res.json(), key=lambda i: i["period_start"])


async def _pause(client, headers, sub_id, on=None):
    body = {"paused_on": str(on)} if on else {}
    return await client.post(f"/api/subscriptions/{sub_id}/pause", json=body, headers=headers)


async def _resume(client, headers, sub_id, on=None):
    body = {"resumed_on": str(on)} if on else {}
    return await client.post(f"/api/subscriptions/{sub_id}/resume", json=body, headers=headers)


async def test_pause_voids_due_bills_after_the_pause_date(client, headers_a):
    _, rec, sub = await _setup(client, headers_a, "PZ-1")
    before = await _invoices(client, headers_a, rec["id"])
    paused_on = TODAY - timedelta(days=75)

    res = await _pause(client, headers_a, sub["id"], paused_on)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "paused"
    assert body["paused_on"] == str(paused_on)

    after = {i["id"]: i for i in await _invoices(client, headers_a, rec["id"])}
    expected_void = [i["number"] for i in before if i["period_start"] >= str(paused_on)]
    assert body["voided_invoices"] == expected_void and expected_void
    for inv in before:
        want = "void" if inv["period_start"] >= str(paused_on) else "due"
        assert after[inv["id"]]["status"] == want

    # Nothing is generated while paused.
    res = await client.post("/api/invoices/generate-missing", json={}, headers=headers_a)
    assert res.json()["created"] == 0


async def test_paid_bills_are_left_alone_by_a_pause(client, headers_a):
    _, rec, sub = await _setup(client, headers_a, "PZ-2")
    latest = (await _invoices(client, headers_a, rec["id"]))[-1]
    await client.patch(
        f"/api/invoices/{latest['id']}", json={"status": "paid"}, headers=headers_a
    )
    res = await _pause(client, headers_a, sub["id"], date.fromisoformat(latest["period_start"]))
    assert res.json()["voided_invoices"] == []


async def test_resume_restarts_billing_from_the_resume_date(client, headers_a):
    _, rec, sub = await _setup(client, headers_a, "PZ-3")
    await _pause(client, headers_a, sub["id"], TODAY - timedelta(days=75))
    resumed_on = TODAY - timedelta(days=10)

    res = await _resume(client, headers_a, sub["id"], resumed_on)
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "active"
    assert res.json()["paused_on"] is None

    res = await client.post("/api/invoices/generate-missing", json={}, headers=headers_a)
    assert res.json()["created"] == 1
    live = [i for i in await _invoices(client, headers_a, rec["id"]) if i["status"] != "void"]
    newest = live[-1]
    assert newest["period_start"] == str(resumed_on)
    # The paused gap is never billed: nothing starts between the pause and the resume.
    assert not any(
        str(TODAY - timedelta(days=75)) <= i["period_start"] < str(resumed_on) for i in live
    )
    # And it stays that way on later runs.
    res = await client.post("/api/invoices/generate-missing", json={}, headers=headers_a)
    assert res.json()["created"] == 0


async def test_resume_inside_a_billed_period_carries_on(client, headers_a):
    """Paused and back within a period already billed (and paid): billing just
    continues with the next period, not from the resume date."""
    _, rec, sub = await _setup(client, headers_a, "PZ-4")
    current = (await _invoices(client, headers_a, rec["id"]))[-1]
    await client.patch(
        f"/api/invoices/{current['id']}", json={"status": "paid"}, headers=headers_a
    )
    await _pause(client, headers_a, sub["id"], date.fromisoformat(current["period_start"]))
    res = await _resume(client, headers_a, sub["id"], TODAY)
    assert res.status_code == 200, res.text

    res = await client.post(
        f"/api/clients/{rec['id']}/invoices/advance", json={"periods": 1}, headers=headers_a
    )
    assert res.json()["created"] == 1
    newest = (await _invoices(client, headers_a, rec["id"]))[-1]
    assert newest["period_start"] == str(
        date.fromisoformat(current["period_end"]) + timedelta(days=1)
    )


async def test_pause_and_resume_guards(client, headers_a):
    _, _, sub = await _setup(client, headers_a, "PZ-5")
    res = await _pause(client, headers_a, sub["id"], TODAY + timedelta(days=1))
    assert res.status_code == 422
    res = await _resume(client, headers_a, sub["id"])
    assert res.status_code == 422  # not paused

    paused_on = TODAY - timedelta(days=5)
    assert (await _pause(client, headers_a, sub["id"], paused_on)).status_code == 200
    assert (await _pause(client, headers_a, sub["id"])).status_code == 422  # already paused
    res = await _resume(client, headers_a, sub["id"], paused_on - timedelta(days=1))
    assert res.status_code == 422  # before the pause

    # Status PATCH can't be used to sneak around pause/resume.
    for status in ("paused", "active"):
        res = await client.patch(
            f"/api/subscriptions/{sub['id']}", json={"status": status}, headers=headers_a
        )
        assert res.status_code == 422


async def test_paused_client_keeps_their_seat(client, headers_a):
    svc, rec, sub = await _setup(client, headers_a, "PZ-6")
    loc = await create_location(client, headers_a, code="L-PZ6")
    ins = await create_instructor(client, headers_a)
    batch = await create_batch(
        client, headers_a, loc["id"], ins["id"], code="PZ6", service_ids=[svc["id"]]
    )
    res = await client.post(
        "/api/enrollments",
        json={"client_id": rec["id"], "batch_id": batch["id"], "start_date": str(TODAY)},
        headers=headers_a,
    )
    assert res.status_code == 201, res.text

    await _pause(client, headers_a, sub["id"])
    roster = (await client.get(f"/api/batches/{batch['id']}/roster", headers=headers_a)).json()
    assert [(e["client_name"], e["paused"]) for e in roster] == [(rec["name"], True)]
    mine = (await client.get(f"/api/clients/{rec['id']}/enrollments", headers=headers_a)).json()
    assert [e["paused"] for e in mine] == [True]

    await _resume(client, headers_a, sub["id"])
    roster = (await client.get(f"/api/batches/{batch['id']}/roster", headers=headers_a)).json()
    assert [e["paused"] for e in roster] == [False]

    # Ending a paused subscription still frees the seat it held.
    await _pause(client, headers_a, sub["id"])
    res = await client.patch(
        f"/api/subscriptions/{sub['id']}", json={"status": "ended"}, headers=headers_a
    )
    assert res.json()["removed_from_batches"] == [batch["name"]]


async def test_payment_difference_can_carry_while_paused(client, headers_a):
    """Billing resumes later, so a paused subscription still has a next bill."""
    _, rec, sub = await _setup(client, headers_a, "PZ-7")
    first = (await _invoices(client, headers_a, rec["id"]))[0]
    await _pause(client, headers_a, sub["id"])
    got = (await client.get(f"/api/invoices/{first['id']}", headers=headers_a)).json()
    assert got["can_carry_forward"] is True
    res = await client.patch(
        f"/api/invoices/{first['id']}",
        json={"status": "paid", "paid_amount": "2700", "carry_forward": True},
        headers=headers_a,
    )
    assert res.status_code == 200, res.text
