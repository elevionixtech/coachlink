"""A batch's services gate enrolment (§5.5): only clients with an active subscription to
one of the batch's services may enrol; a serviceless batch stays open."""

from datetime import date, timedelta

from tests.conftest import (
    create_batch,
    create_client_rec,
    create_instructor,
    create_location,
    create_service,
)


async def test_batches_ordered_by_schedule(client, headers_a):
    """Batches list earliest-first by schedule (date then time); unscheduled last."""
    loc = await create_location(client, headers_a)
    ins = await create_instructor(client, headers_a)
    today = str(date.today())
    tomorrow = str(date.today() + timedelta(days=1))
    await create_batch(client, headers_a, loc["id"], ins["id"], code="EVE",
                       name="Evening", start_date=today, start_time="18:00:00")
    await create_batch(client, headers_a, loc["id"], ins["id"], code="MORN",
                       name="Morning", start_date=today, start_time="06:00:00")
    await create_batch(client, headers_a, loc["id"], ins["id"], code="TMRW",
                       name="Tomorrow", start_date=tomorrow, start_time="06:00:00")
    await create_batch(client, headers_a, loc["id"], ins["id"], code="NONE",
                       name="Unscheduled", start_date=None)

    listed = (await client.get("/api/batches", headers=headers_a)).json()["items"]
    assert [b["code"] for b in listed] == ["MORN", "EVE", "TMRW", "NONE"]


async def _batch_with_services(client, headers, service_ids, code="BS-1"):
    loc = await create_location(client, headers, code=f"L-{code}")
    ins = await create_instructor(client, headers)
    return await create_batch(
        client, headers, loc["id"], ins["id"], code=code, service_ids=service_ids
    )


async def _subscribe(client, headers, client_id, service_id):
    res = await client.post(
        f"/api/clients/{client_id}/subscriptions",
        json={"service_id": service_id, "start_date": str(date.today())},
        headers=headers,
    )
    assert res.status_code == 201, res.text
    return res.json()


async def _enroll(client, headers, client_id, batch_id):
    return await client.post(
        "/api/enrollments",
        json={"client_id": client_id, "batch_id": batch_id, "start_date": str(date.today())},
        headers=headers,
    )


async def test_eligible_batches_for_client(client, headers_a):
    """/clients/{id}/eligible-batches lists batches the client may enrol in — matched by
    active subscription or open (serviceless) — in schedule order, and nothing once the
    client is already enrolled."""
    loc = await create_location(client, headers_a)
    ins = await create_instructor(client, headers_a)
    yoga = await create_service(client, headers_a, sku="EB-YOGA")
    pilates = await create_service(client, headers_a, sku="EB-PIL")
    rec = await create_client_rec(client, headers_a)
    await _subscribe(client, headers_a, rec["id"], yoga["id"])

    async def make(code, name, services, start_time):
        return await create_batch(
            client, headers_a, loc["id"], ins["id"], code=code, name=name,
            service_ids=services, start_time=start_time,
        )

    await make("EB-EVE", "Evening", [yoga["id"]], "18:00:00")
    await make("EB-MORN", "Morning", [yoga["id"]], "06:00:00")
    await make("EB-OTHER", "Pilates", [pilates["id"]], "09:00:00")  # not subscribed
    await make("EB-OPEN", "Open", [], "12:00:00")  # serviceless — open to all

    res = await client.get(f"/api/clients/{rec['id']}/eligible-batches", headers=headers_a)
    assert res.status_code == 200, res.text
    listed = res.json()
    # Schedule order (all start today): 06:00, 12:00, 18:00. Pilates (09:00) excluded.
    assert [b["code"] for b in listed] == ["EB-MORN", "EB-OPEN", "EB-EVE"]

    # Once enrolled anywhere, no batch is offered (one batch per client, §5.5).
    morn_id = next(b["id"] for b in listed if b["code"] == "EB-MORN")
    assert (await _enroll(client, headers_a, rec["id"], morn_id)).status_code == 201
    res = await client.get(f"/api/clients/{rec['id']}/eligible-batches", headers=headers_a)
    assert res.json() == []


async def test_batch_stores_its_services(client, headers_a):
    svc = await create_service(client, headers_a, sku="BS-SVC")
    batch = await _batch_with_services(client, headers_a, [svc["id"]])
    assert [s["id"] for s in batch["services"]] == [svc["id"]]
    # And it round-trips on read.
    got = (await client.get(f"/api/batches/{batch['id']}", headers=headers_a)).json()
    assert [s["sku"] for s in got["services"]] == ["BS-SVC"]


async def test_subscribed_client_can_enrol(client, headers_a):
    svc = await create_service(client, headers_a, sku="BS-OK")
    batch = await _batch_with_services(client, headers_a, [svc["id"]], code="BS-OK")
    rec = await create_client_rec(client, headers_a)
    await _subscribe(client, headers_a, rec["id"], svc["id"])
    res = await _enroll(client, headers_a, rec["id"], batch["id"])
    assert res.status_code == 201, res.text


async def test_unsubscribed_client_is_refused(client, headers_a):
    svc = await create_service(client, headers_a, sku="BS-NO")
    batch = await _batch_with_services(client, headers_a, [svc["id"]], code="BS-NO")
    rec = await create_client_rec(client, headers_a)  # no subscription
    res = await _enroll(client, headers_a, rec["id"], batch["id"])
    assert res.status_code == 422
    assert "active subscription" in res.json()["detail"]


async def test_subscription_to_a_different_service_does_not_qualify(client, headers_a):
    wanted = await create_service(client, headers_a, sku="BS-WANT")
    other = await create_service(client, headers_a, sku="BS-OTHER")
    batch = await _batch_with_services(client, headers_a, [wanted["id"]], code="BS-DIFF")
    rec = await create_client_rec(client, headers_a)
    await _subscribe(client, headers_a, rec["id"], other["id"])
    res = await _enroll(client, headers_a, rec["id"], batch["id"])
    assert res.status_code == 422


async def test_ended_subscription_does_not_qualify(client, headers_a):
    svc = await create_service(client, headers_a, sku="BS-END")
    batch = await _batch_with_services(client, headers_a, [svc["id"]], code="BS-END")
    rec = await create_client_rec(client, headers_a)
    sub = await _subscribe(client, headers_a, rec["id"], svc["id"])
    await client.patch(f"/api/subscriptions/{sub['id']}", json={"status": "ended"}, headers=headers_a)
    res = await _enroll(client, headers_a, rec["id"], batch["id"])
    assert res.status_code == 422


async def test_serviceless_batch_stays_open(client, headers_a):
    """Backwards-compatible: a batch with no listed service admits anyone."""
    batch = await _batch_with_services(client, headers_a, [], code="BS-OPEN")
    rec = await create_client_rec(client, headers_a)  # no subscription at all
    res = await _enroll(client, headers_a, rec["id"], batch["id"])
    assert res.status_code == 201, res.text


async def test_batch_cannot_reference_another_orgs_service(client, headers_a, headers_b):
    """A new id-taking body field must 404 on a foreign tenant's id (§5.6)."""
    svc_b = await create_service(client, headers_b, sku="B-SVC")
    loc = await create_location(client, headers_a, code="L-X")
    ins = await create_instructor(client, headers_a)
    res = await client.post(
        "/api/batches",
        json={
            "name": "X", "code": "X-SVC", "status": "active",
            "location_id": loc["id"], "instructor_id": ins["id"],
            "service_ids": [svc_b["id"]],
        },
        headers=headers_a,
    )
    assert res.status_code == 404


async def _eligible(client, headers, batch_id):
    res = await client.get(f"/api/batches/{batch_id}/eligible-clients", headers=headers)
    assert res.status_code == 200, res.text
    return {c["name"] for c in res.json()}


async def test_eligible_clients_only_lists_subscribers(client, headers_a):
    svc = await create_service(client, headers_a, sku="EL-SVC")
    other = await create_service(client, headers_a, sku="EL-OTHER")
    batch = await _batch_with_services(client, headers_a, [svc["id"]], code="EL-B")

    yes = await create_client_rec(client, headers_a, name="Subscriber")
    await _subscribe(client, headers_a, yes["id"], svc["id"])
    await create_client_rec(client, headers_a, name="No Sub")
    wrong = await create_client_rec(client, headers_a, name="Wrong Service")
    await _subscribe(client, headers_a, wrong["id"], other["id"])

    eligible = await _eligible(client, headers_a, batch["id"])
    assert "Subscriber" in eligible
    assert "No Sub" not in eligible
    assert "Wrong Service" not in eligible


async def test_eligible_excludes_already_enrolled(client, headers_a):
    svc = await create_service(client, headers_a, sku="EL2-SVC")
    batch = await _batch_with_services(client, headers_a, [svc["id"]], code="EL2-B")
    rec = await create_client_rec(client, headers_a, name="Already In")
    await _subscribe(client, headers_a, rec["id"], svc["id"])
    assert "Already In" in await _eligible(client, headers_a, batch["id"])

    await _enroll(client, headers_a, rec["id"], batch["id"])
    assert "Already In" not in await _eligible(client, headers_a, batch["id"])


async def test_open_batch_lists_every_client(client, headers_a):
    batch = await _batch_with_services(client, headers_a, [], code="EL3-B")
    await create_client_rec(client, headers_a, name="Anyone")
    assert "Anyone" in await _eligible(client, headers_a, batch["id"])


async def test_eligible_clients_is_org_scoped(client, headers_a, headers_b):
    svc = await create_service(client, headers_a, sku="EL4-SVC")
    batch = await _batch_with_services(client, headers_a, [svc["id"]], code="EL4-B")
    assert (
        await client.get(f"/api/batches/{batch['id']}/eligible-clients", headers=headers_b)
    ).status_code == 404


# ---------------------------------------------------------------- days of week


async def test_batch_days_of_week(client, headers_a):
    loc = await create_location(client, headers_a, code="DOW")
    ins = await create_instructor(client, headers_a)
    batch = await create_batch(
        client, headers_a, loc["id"], ins["id"], code="DOW-1",
        days_of_week=["Mon", "Wed", "Fri"],
    )
    assert batch["days_of_week"] == ["Mon", "Wed", "Fri"]

    got = (await client.get(f"/api/batches/{batch['id']}", headers=headers_a)).json()
    assert got["days_of_week"] == ["Mon", "Wed", "Fri"]

    res = await client.patch(
        f"/api/batches/{batch['id']}", json={"days_of_week": ["Tue", "Thu"]}, headers=headers_a
    )
    assert res.json()["days_of_week"] == ["Tue", "Thu"]


async def test_batch_days_default_empty(client, headers_a):
    loc = await create_location(client, headers_a, code="DOW2")
    ins = await create_instructor(client, headers_a)
    batch = await create_batch(client, headers_a, loc["id"], ins["id"], code="DOW-2")
    assert batch["days_of_week"] == []


async def test_batch_invalid_day_rejected(client, headers_a):
    loc = await create_location(client, headers_a, code="DOW3")
    ins = await create_instructor(client, headers_a)
    res = await client.post(
        "/api/batches",
        json={
            "name": "X", "code": "DOW-3", "status": "active",
            "location_id": loc["id"], "instructor_id": ins["id"],
            "days_of_week": ["Funday"],
        },
        headers=headers_a,
    )
    assert res.status_code == 422


# ---------------------------------------------------------------- one batch per client


async def _open_batch(client, headers, code):
    loc = await create_location(client, headers, code=f"L-{code}")
    ins = await create_instructor(client, headers)
    return await create_batch(client, headers, loc["id"], ins["id"], code=code)


async def test_client_cannot_join_a_second_batch(client, headers_a):
    b1 = await _open_batch(client, headers_a, "OB-1")
    b2 = await _open_batch(client, headers_a, "OB-2")
    rec = await create_client_rec(client, headers_a)
    assert (await _enroll(client, headers_a, rec["id"], b1["id"])).status_code == 201
    res = await _enroll(client, headers_a, rec["id"], b2["id"])
    assert res.status_code == 409
    assert "only one batch" in res.json()["detail"]


async def test_remove_from_batch_then_can_join_another(client, headers_a):
    b1 = await _open_batch(client, headers_a, "RM-1")
    b2 = await _open_batch(client, headers_a, "RM-2")
    rec = await create_client_rec(client, headers_a)
    e1 = (await _enroll(client, headers_a, rec["id"], b1["id"])).json()

    # remove from b1
    res = await client.delete(f"/api/enrollments/{e1['id']}", headers=headers_a)
    assert res.status_code == 204
    # now free to join b2
    assert (await _enroll(client, headers_a, rec["id"], b2["id"])).status_code == 201


async def test_remove_enrollment_is_org_scoped(client, headers_a, headers_b):
    b = await _open_batch(client, headers_a, "RM-ORG")
    rec = await create_client_rec(client, headers_a)
    e = (await _enroll(client, headers_a, rec["id"], b["id"])).json()
    assert (await client.delete(f"/api/enrollments/{e['id']}", headers=headers_b)).status_code == 404
    assert (await client.delete(f"/api/enrollments/{e['id']}", headers=headers_a)).status_code == 204


async def test_eligible_excludes_clients_in_other_batches(client, headers_a):
    """One batch per client, so someone in another batch isn't eligible for this one."""
    b1 = await _open_batch(client, headers_a, "EL-OTHER-1")
    b2 = await _open_batch(client, headers_a, "EL-OTHER-2")
    in_b1 = await create_client_rec(client, headers_a, name="Already In B1")
    await create_client_rec(client, headers_a, name="Free Agent")
    await _enroll(client, headers_a, in_b1["id"], b1["id"])

    eligible = await _eligible(client, headers_a, b2["id"])
    assert "Free Agent" in eligible
    assert "Already In B1" not in eligible  # in another batch -> not eligible


# ---------------------------------------------------------------- ending a subscription


async def _enrol(client, headers, client_id, batch_id):
    res = await client.post(
        "/api/enrollments",
        json={"client_id": client_id, "batch_id": batch_id, "start_date": str(date.today())},
        headers=headers,
    )
    assert res.status_code == 201, res.text


async def _enrolments(client, headers, client_id):
    res = await client.get(f"/api/clients/{client_id}/enrollments", headers=headers)
    return [e["batch_name"] for e in res.json()]


async def _end(client, headers, sub_id):
    res = await client.patch(
        f"/api/subscriptions/{sub_id}", json={"status": "ended"}, headers=headers
    )
    assert res.status_code == 200, res.text
    return res.json()


async def test_ending_a_subscription_removes_the_enrollment_it_allowed(client, headers_a):
    svc = await create_service(client, headers_a, sku="END-1")
    batch = await _batch_with_services(client, headers_a, [svc["id"]], code="END-1")
    rec = await create_client_rec(client, headers_a)
    sub = await _subscribe(client, headers_a, rec["id"], svc["id"])
    await _enrol(client, headers_a, rec["id"], batch["id"])

    out = await _end(client, headers_a, sub["id"])
    assert out["status"] == "ended"
    assert out["removed_from_batches"] == [batch["name"]]
    assert await _enrolments(client, headers_a, rec["id"]) == []


async def test_enrollment_kept_when_another_subscription_still_qualifies(client, headers_a):
    """The batch takes either service; the client still has the other one."""
    yoga = await create_service(client, headers_a, sku="END-Y")
    pilates = await create_service(client, headers_a, sku="END-P")
    batch = await _batch_with_services(client, headers_a, [yoga["id"], pilates["id"]], code="END-2")
    rec = await create_client_rec(client, headers_a)
    sub_yoga = await _subscribe(client, headers_a, rec["id"], yoga["id"])
    await _subscribe(client, headers_a, rec["id"], pilates["id"])
    await _enrol(client, headers_a, rec["id"], batch["id"])

    out = await _end(client, headers_a, sub_yoga["id"])
    assert out["removed_from_batches"] == []
    assert await _enrolments(client, headers_a, rec["id"]) == [batch["name"]]


async def test_open_batch_enrollment_survives_ending(client, headers_a):
    """A serviceless batch never depended on the subscription."""
    svc = await create_service(client, headers_a, sku="END-O")
    batch = await _batch_with_services(client, headers_a, [], code="END-3")
    rec = await create_client_rec(client, headers_a)
    sub = await _subscribe(client, headers_a, rec["id"], svc["id"])
    await _enrol(client, headers_a, rec["id"], batch["id"])

    out = await _end(client, headers_a, sub["id"])
    assert out["removed_from_batches"] == []
    assert await _enrolments(client, headers_a, rec["id"]) == [batch["name"]]


async def test_ending_an_already_ended_subscription_is_harmless(client, headers_a):
    svc = await create_service(client, headers_a, sku="END-4")
    rec = await create_client_rec(client, headers_a)
    sub = await _subscribe(client, headers_a, rec["id"], svc["id"])
    await _end(client, headers_a, sub["id"])
    out = await _end(client, headers_a, sub["id"])
    assert out["removed_from_batches"] == []
