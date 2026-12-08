"""Correcting a paid invoice's payment entry (§3.8): an admin fixes a mis-keyed amount,
date or mode. The old entry is reversed before the new one applies, so a carried
difference is never counted twice."""

from tests.conftest import create_client_rec, create_service


async def _setup(client, headers, sku):
    svc = await create_service(client, headers, sku=sku, rate="3000")
    rec = await create_client_rec(client, headers)
    await client.post(
        f"/api/clients/{rec['id']}/subscriptions",
        json={"service_id": svc["id"], "start_date": "2026-05-01"},
        headers=headers,
    )
    await client.post("/api/invoices/generate-missing", json={}, headers=headers)
    res = await client.get("/api/invoices", headers=headers)
    invs = sorted(res.json()["items"], key=lambda i: i["period_start"])
    return rec, invs


async def _pay(client, headers, inv, **body):
    res = await client.patch(
        f"/api/invoices/{inv['id']}", json={"status": "paid", **body}, headers=headers
    )
    assert res.status_code == 200, res.text
    return res.json()


async def _correct(client, headers, inv, **body):
    payload = {"paid_amount": "3000", "payment_date": "2026-05-03", "payment_method": "Cash"}
    return await client.put(
        f"/api/invoices/{inv['id']}/payment", json={**payload, **body}, headers=headers
    )


async def _carry(client, headers, client_id):
    subs = (await client.get(f"/api/clients/{client_id}/subscriptions", headers=headers)).json()
    return subs[0]["carry_balance"]


async def test_admin_corrects_a_mis_keyed_payment(client, headers_a):
    rec, invs = await _setup(client, headers_a, "COR1")
    paid = await _pay(client, headers_a, invs[0], paid_amount="300")  # meant 3000
    assert paid["can_edit_payment"] is True

    res = await _correct(client, headers_a, invs[0], paid_amount="3000")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["paid_amount"] == "3000.00"
    assert body["payment_date"] == "2026-05-03"
    assert body["payment_method"] == "Cash"
    assert body["status"] == "paid"
    assert body["difference_carried"] is False
    assert await _carry(client, headers_a, rec["id"]) == "0.00"


async def test_staff_cannot_correct_a_payment(client, headers_a, headers_a_staff):
    _, invs = await _setup(client, headers_a, "COR2")
    await _pay(client, headers_a, invs[0])
    res = await _correct(client, headers_a_staff, invs[0])
    assert res.status_code == 403
    as_staff = await client.get(f"/api/invoices/{invs[0]['id']}", headers=headers_a_staff)
    assert as_staff.json()["can_edit_payment"] is False


async def test_only_a_paid_invoice_can_be_corrected(client, headers_a):
    _, invs = await _setup(client, headers_a, "COR3")
    res = await _correct(client, headers_a, invs[0])
    assert res.status_code == 422


async def _amount(client, headers, inv):
    return (await client.get(f"/api/invoices/{inv['id']}", headers=headers)).json()["amount"]


async def test_correction_reverses_a_carried_shortfall(client, headers_a):
    """Keyed 2700 and carried 300 onto the next bill; really 3000 was paid — the next
    bill drops back to 3000."""
    rec, invs = await _setup(client, headers_a, "COR4")
    await _pay(client, headers_a, invs[0], paid_amount="2700", carry_forward=True)
    assert await _amount(client, headers_a, invs[1]) == "3300.00"

    res = await _correct(client, headers_a, invs[0], paid_amount="3000")
    assert res.status_code == 200, res.text
    assert res.json()["difference_carried"] is False
    assert await _amount(client, headers_a, invs[1]) == "3000.00"
    assert await _carry(client, headers_a, rec["id"]) == "0.00"


async def test_correction_can_re_carry_a_different_difference(client, headers_a):
    rec, invs = await _setup(client, headers_a, "COR5")
    await _pay(client, headers_a, invs[0], paid_amount="2700", carry_forward=True)

    res = await _correct(client, headers_a, invs[0], paid_amount="2500", carry_forward=True)
    assert res.status_code == 200, res.text
    assert res.json()["difference_carried"] is True
    assert await _amount(client, headers_a, invs[1]) == "3500.00"  # not 3800


async def test_correction_after_the_next_bill_was_paid_moves_on(client, headers_a):
    """The 300 shortfall was on the next bill, which has since been paid at 3300.
    Correcting to a full payment can't rewrite a paid bill, so a 300 credit lands on
    the bill due after it."""
    rec, invs = await _setup(client, headers_a, "COR6")
    await _pay(client, headers_a, invs[0], paid_amount="2700", carry_forward=True)
    await _pay(client, headers_a, invs[1])  # paid in full at 3300

    res = await _correct(client, headers_a, invs[0], paid_amount="3000")
    assert res.status_code == 200, res.text
    assert await _amount(client, headers_a, invs[1]) == "3300.00"
    assert await _amount(client, headers_a, invs[2]) == "2700.00"
    assert await _carry(client, headers_a, rec["id"]) == "0.00"


async def test_marking_a_paid_invoice_paid_again_is_refused(client, headers_a):
    """Re-recording would carry the difference twice; corrections go through PUT."""
    _, invs = await _setup(client, headers_a, "COR7")
    await _pay(client, headers_a, invs[0], paid_amount="2700", carry_forward=True)
    res = await client.patch(
        f"/api/invoices/{invs[0]['id']}",
        json={"status": "paid", "paid_amount": "2700", "carry_forward": True},
        headers=headers_a,
    )
    assert res.status_code == 422
    assert await _amount(client, headers_a, invs[1]) == "3300.00"


async def test_carry_needs_an_active_subscription(client, headers_a):
    rec, invs = await _setup(client, headers_a, "COR8")
    await _pay(client, headers_a, invs[0])
    subs = (
        await client.get(f"/api/clients/{rec['id']}/subscriptions", headers=headers_a)
    ).json()
    await client.patch(
        f"/api/subscriptions/{subs[0]['id']}", json={"status": "ended"}, headers=headers_a
    )
    res = await _correct(client, headers_a, invs[0], paid_amount="2500", carry_forward=True)
    assert res.status_code == 422
