"""Tenant isolation suite (§5.6) — the guard for app-layer enforcement."""

from tests.conftest import (
    create_batch,
    create_client_rec,
    create_instructor,
    create_location,
    create_pricing_option,
    create_service,
)


async def test_lists_are_org_scoped(client, headers_a, headers_b):
    await create_service(client, headers_a, sku="A-SKU")
    await create_client_rec(client, headers_a, name="Only A")
    await create_pricing_option(client, headers_a, name="Only A Plan")
    for path in ("/api/services", "/api/clients"):
        res = await client.get(path, headers=headers_b)
        assert res.status_code == 200
        assert res.json()["items"] == []
    # The catalog is an unpaginated list — B must not see A's tiers.
    res = await client.get("/api/pricing-options", headers=headers_b)
    assert res.status_code == 200
    assert res.json() == []


async def test_foreign_tenant_reads_and_mutations_404(client, headers_a, headers_b):
    service = await create_service(client, headers_a)
    cl = await create_client_rec(client, headers_a)
    instructor = await create_instructor(client, headers_a)
    location = await create_location(client, headers_a)
    batch = await create_batch(client, headers_a, location["id"], instructor["id"])
    option = await create_pricing_option(client, headers_a)

    checks = [
        ("/api/services/", service["id"]),
        ("/api/clients/", cl["id"]),
        ("/api/instructors/", instructor["id"]),
        ("/api/locations/", location["id"]),
        ("/api/batches/", batch["id"]),
        ("/api/pricing-options/", option["id"]),
    ]
    for prefix, obj_id in checks:
        assert (await client.get(prefix + obj_id, headers=headers_b)).status_code == 404
        assert (
            await client.patch(prefix + obj_id, json={"name": "X"}, headers=headers_b)
        ).status_code == 404
        assert (await client.delete(prefix + obj_id, headers=headers_b)).status_code == 404
        # And the owner still sees it.
        assert (await client.get(prefix + obj_id, headers=headers_a)).status_code == 200


async def test_cross_org_reference_ids_rejected_as_404(client, headers_a, headers_b):
    # Org B resources
    instructor_b = await create_instructor(client, headers_b)
    location_b = await create_location(client, headers_b)
    client_b = await create_client_rec(client, headers_b)
    service_b = await create_service(client, headers_b)
    batch_b = await create_batch(client, headers_b, location_b["id"], instructor_b["id"])

    # Org A tries to attach org B's ids
    instructor_a = await create_instructor(client, headers_a)
    location_a = await create_location(client, headers_a)
    client_a = await create_client_rec(client, headers_a)

    res = await client.post(
        "/api/batches",
        json={
            "name": "X",
            "code": "X-1",
            "location_id": location_b["id"],
            "instructor_id": instructor_a["id"],
        },
        headers=headers_a,
    )
    assert res.status_code == 404

    res = await client.post(
        "/api/batches",
        json={
            "name": "X",
            "code": "X-1",
            "location_id": location_a["id"],
            "instructor_id": instructor_b["id"],
        },
        headers=headers_a,
    )
    assert res.status_code == 404

    res = await client.post(
        "/api/enrollments",
        json={
            "client_id": client_a["id"],
            "batch_id": batch_b["id"],
            "start_date": "2026-07-01",
        },
        headers=headers_a,
    )
    assert res.status_code == 404

    res = await client.post(
        "/api/enrollments",
        json={
            "client_id": client_b["id"],
            "batch_id": batch_b["id"],
            "start_date": "2026-07-01",
        },
        headers=headers_a,
    )
    assert res.status_code == 404

    res = await client.post(
        f"/api/clients/{client_a['id']}/subscriptions",
        json={"service_id": service_b["id"], "start_date": "2026-07-01"},
        headers=headers_a,
    )
    assert res.status_code == 404

    res = await client.patch(
        f"/api/clients/{client_a['id']}",
        json={"family_link_id": client_b["id"]},
        headers=headers_a,
    )
    assert res.status_code == 404

    # A service in org A may not price org B's option (§3.7).
    option_b = await create_pricing_option(client, headers_b, name="B Plan")
    res = await client.post(
        "/api/services",
        json={
            "name": "Leaky",
            "sku": "LEAK-1",
            "service_type": "Subscription",
            "delivery_mode": "Offline",
            "rate": "100",
            "pricing_options": [
                {
                    "pricing_option_id": option_b["id"],
                    "pricing_mode": "discount_pct",
                    "value": "10",
                }
            ],
        },
        headers=headers_a,
    )
    assert res.status_code == 404

    # Nor may a PATCH sneak it in afterwards.
    service_a = await create_service(client, headers_a, sku="A-OK")
    res = await client.patch(
        f"/api/services/{service_a['id']}",
        json={
            "pricing_options": [
                {
                    "pricing_option_id": option_b["id"],
                    "pricing_mode": "discount_pct",
                    "value": "10",
                }
            ]
        },
        headers=headers_a,
    )
    assert res.status_code == 404

    # Nor may a subscription reference it.
    res = await client.post(
        f"/api/clients/{client_a['id']}/subscriptions",
        json={
            "service_id": service_a["id"],
            "start_date": "2026-07-01",
            "pricing_option_id": option_b["id"],
        },
        headers=headers_a,
    )
    assert res.status_code == 404


async def test_per_org_uniqueness(client, headers_a, headers_b):
    # Same SKU in two orgs is fine; duplicate within one org conflicts.
    await create_service(client, headers_a, sku="SHARED")
    await create_service(client, headers_b, sku="SHARED")
    res = await client.post(
        "/api/services",
        json={
            "name": "Dup",
            "sku": "SHARED",
            "service_type": "Subscription",
            "delivery_mode": "Offline",
            "rate": "100",
        },
        headers=headers_a,
    )
    assert res.status_code == 409

    # Same location code across orgs fine, dup within org conflicts.
    await create_location(client, headers_a, code="MAIN")
    await create_location(client, headers_b, code="MAIN")
    res = await client.post(
        "/api/locations", json={"name": "Dup", "code": "MAIN"}, headers=headers_a
    )
    assert res.status_code == 409

    # Two orgs may both call a tier "Corporate Plan"; one org may not have it twice.
    await create_pricing_option(client, headers_a, name="Corporate Plan")
    await create_pricing_option(client, headers_b, name="Corporate Plan")
    res = await client.post(
        "/api/pricing-options", json={"name": "Corporate Plan"}, headers=headers_a
    )
    assert res.status_code == 409


async def test_role_matrix(client, seed, headers_a, headers_a_staff, headers_b, headers_root):
    org_a_id = str(seed["org_a"].id)
    member = {"name": "New", "username": "new-user", "password": "pass1234", "role": "staff"}

    # Staff cannot manage members.
    res = await client.post(
        f"/api/organisations/{org_a_id}/members", json=member, headers=headers_a_staff
    )
    assert res.status_code == 403

    # Foreign org admin gets 404, never a 403 (no existence leak).
    res = await client.post(
        f"/api/organisations/{org_a_id}/members", json=member, headers=headers_b
    )
    assert res.status_code == 404

    # Own admin can add; created members can never be superadmin.
    res = await client.post(
        f"/api/organisations/{org_a_id}/members", json=member, headers=headers_a
    )
    assert res.status_code == 201
    res = await client.post(
        f"/api/organisations/{org_a_id}/members",
        json={**member, "username": "evil", "role": "superadmin"},
        headers=headers_a,
    )
    assert res.status_code == 422

    # Superadmin manages any org but gets 403 on all domain APIs.
    res = await client.post(
        f"/api/organisations/{org_a_id}/members",
        json={**member, "username": "via-root"},
        headers=headers_root,
    )
    assert res.status_code == 201
    for path in ("/api/clients", "/api/services", "/api/dashboard", "/api/invoices"):
        assert (await client.get(path, headers=headers_root)).status_code == 403

    # Org users get 403 on platform APIs.
    assert (await client.get("/api/admin/organisations", headers=headers_a)).status_code == 403


async def test_username_unique_per_org_but_reusable_across_orgs(
    client, seed, headers_a, headers_b
):
    org_a_id = str(seed["org_a"].id)
    org_b_id = str(seed["org_b"].id)
    member = {"name": "Sam", "username": "sam", "password": "pass1234", "role": "staff"}
    assert (
        await client.post(
            f"/api/organisations/{org_a_id}/members", json=member, headers=headers_a
        )
    ).status_code == 201
    assert (
        await client.post(
            f"/api/organisations/{org_b_id}/members", json=member, headers=headers_b
        )
    ).status_code == 201
    assert (
        await client.post(
            f"/api/organisations/{org_a_id}/members", json=member, headers=headers_a
        )
    ).status_code == 409


async def test_invoice_mutations_are_org_scoped(client, headers_a, headers_b):
    """Invoice edits — period, one-off details, payment correction — answer 404 to a
    foreign org's admin, and leave the invoice untouched."""
    service = await create_service(client, headers_a, sku="ISO-INV")
    cl = await create_client_rec(client, headers_a)
    await client.post(
        f"/api/clients/{cl['id']}/subscriptions",
        json={"service_id": service["id"], "start_date": "2026-05-01"},
        headers=headers_a,
    )
    await client.post("/api/invoices/generate-missing", json={}, headers=headers_a)
    inv = (await client.get("/api/invoices", headers=headers_a)).json()["items"][0]
    await client.patch(f"/api/invoices/{inv['id']}", json={"status": "paid"}, headers=headers_a)

    path = f"/api/invoices/{inv['id']}"
    attempts = [
        client.patch(
            path, json={"period_end": "2026-12-31", "allow_overlap": True}, headers=headers_b
        ),
        client.put(
            path,
            json={
                "client_id": None,
                "bill_to_name": "X",
                "description": "X",
                "amount": "1",
                "issue_date": "2026-07-01",
            },
            headers=headers_b,
        ),
        client.put(
            f"{path}/payment",
            json={"paid_amount": "1", "payment_date": "2026-07-01", "payment_method": "Cash"},
            headers=headers_b,
        ),
    ]
    for attempt in attempts:
        assert (await attempt).status_code == 404

    after = (await client.get(path, headers=headers_a)).json()
    assert after["period_end"] == inv["period_end"]
    assert after["paid_amount"] == inv["amount"]


async def test_pause_and_resume_are_org_scoped(client, headers_a, headers_b):
    service = await create_service(client, headers_a, sku="ISO-PZ")
    cl = await create_client_rec(client, headers_a)
    sub = (
        await client.post(
            f"/api/clients/{cl['id']}/subscriptions",
            json={"service_id": service["id"], "start_date": "2026-05-01"},
            headers=headers_a,
        )
    ).json()
    for action in ("pause", "resume"):
        res = await client.post(f"/api/subscriptions/{sub['id']}/{action}", json={}, headers=headers_b)
        assert res.status_code == 404
    subs = (await client.get(f"/api/clients/{cl['id']}/subscriptions", headers=headers_a)).json()
    assert subs[0]["status"] == "active"
