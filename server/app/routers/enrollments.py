import uuid

import sqlalchemy as sa
from fastapi import APIRouter, HTTPException

from app.deps import OrgUser, SessionDep
from app.models import (
    Batch,
    CapacityPolicy,
    Client,
    Enrollment,
    Subscription,
    SubscriptionStatus,
    batch_service,
)
from app.routers.common import (
    PAGE_LIMIT_DEFAULT,
    clamp_limit,
    get_owned_or_404,
    next_cursor,
)
from app.schemas import EnrollmentIn, EnrollmentOut, Page

router = APIRouter(prefix="/enrollments", tags=["enrollments"])


def enrollment_out(e: Enrollment, capacity_warning: str | None = None) -> EnrollmentOut:
    return EnrollmentOut(
        id=e.id,
        client_id=e.client_id,
        batch_id=e.batch_id,
        client_name=e.client.name if e.client else None,
        batch_name=e.batch.name if e.batch else None,
        batch_code=e.batch.code if e.batch else None,
        start_date=e.start_date,
        capacity_warning=capacity_warning,
        created_at=e.created_at,
    )


async def paused_enrollments(session: SessionDep, enrollments: list[Enrollment]) -> set:
    """Ids of enrollments whose client is on hold for that batch (§3.7): their
    subscriptions for it are paused and none is active. For an open (serviceless)
    batch, any subscription counts."""
    if not enrollments:
        return set()
    client_ids = {e.client_id for e in enrollments}
    batch_ids = {e.batch_id for e in enrollments}
    subs = (
        await session.execute(
            sa.select(
                Subscription.client_id, Subscription.service_id, Subscription.status
            ).where(
                Subscription.client_id.in_(client_ids),
                Subscription.status != SubscriptionStatus.ended,
            )
        )
    ).all()
    links = (
        await session.execute(
            sa.select(batch_service.c.batch_id, batch_service.c.service_id).where(
                batch_service.c.batch_id.in_(batch_ids)
            )
        )
    ).all()
    services: dict = {}
    for batch_id, service_id in links:
        services.setdefault(batch_id, set()).add(service_id)

    paused = set()
    for e in enrollments:
        wanted = services.get(e.batch_id)
        statuses = {
            status
            for client_id, service_id, status in subs
            if client_id == e.client_id and (not wanted or service_id in wanted)
        }
        if SubscriptionStatus.paused in statuses and SubscriptionStatus.active not in statuses:
            paused.add(e.id)
    return paused


@router.get("")
async def list_enrollments(
    ctx: OrgUser,
    session: SessionDep,
    cursor: int = 0,
    limit: int = PAGE_LIMIT_DEFAULT,
) -> Page[EnrollmentOut]:
    limit = clamp_limit(limit)
    stmt = (
        sa.select(Enrollment)
        .join(Client, Enrollment.client_id == Client.id)
        .where(Client.org_id == ctx.org.id)
        .order_by(Enrollment.created_at.desc(), Enrollment.id)
        .offset(cursor)
        .limit(limit + 1)
    )
    rows = (await session.scalars(stmt)).unique().all()
    return Page(
        items=[enrollment_out(e) for e in rows[:limit]],
        next_cursor=next_cursor(cursor, limit, len(rows)),
    )


@router.post("", status_code=201)
async def create_enrollment(
    body: EnrollmentIn, ctx: OrgUser, session: SessionDep
) -> EnrollmentOut:
    await get_owned_or_404(session, Client, body.client_id, ctx.org.id)
    batch = await get_owned_or_404(session, Batch, body.batch_id, ctx.org.id)

    # A client may be in only one batch at a time (§5.5). Reject if already enrolled
    # anywhere — remove them from the current batch first.
    existing = await session.scalar(
        sa.select(Enrollment)
        .where(Enrollment.client_id == body.client_id)
        .limit(1)
    )
    if existing is not None:
        where = (
            "this batch"
            if existing.batch_id == body.batch_id
            else f"'{existing.batch.name}'"
        )
        raise HTTPException(
            409,
            detail=(
                f"Client is already enrolled in {where} — "
                "a client can be in only one batch."
            ),
        )

    # A batch that lists services only admits clients actively subscribed to one of them
    # (§5.5). A batch with no listed service stays open to anyone.
    batch_service_ids = [s.id for s in batch.services]
    if batch_service_ids:
        subscribed = await session.scalar(
            sa.select(Subscription.id).where(
                Subscription.client_id == body.client_id,
                Subscription.service_id.in_(batch_service_ids),
                Subscription.status == SubscriptionStatus.active,
            )
        )
        if not subscribed:
            names = ", ".join(s.name for s in batch.services)
            raise HTTPException(
                422,
                detail=(
                    "Client needs an active subscription to one of this batch's services "
                    f"to enrol ({names})."
                ),
            )

    # Capacity comes from the batch's location; behavior follows the org policy (§5.5).
    capacity = batch.location.capacity_per_batch if batch.location else None
    capacity_warning: str | None = None
    if capacity is not None:
        enrolled = (
            await session.scalar(
                sa.select(sa.func.count()).where(Enrollment.batch_id == batch.id)
            )
            or 0
        )
        if enrolled >= capacity:
            if ctx.org.capacity_policy == CapacityPolicy.block:
                raise HTTPException(409, detail=f"Batch is at capacity ({enrolled}/{capacity})")
            capacity_warning = f"Batch is over capacity ({enrolled + 1}/{capacity})"

    enrollment = Enrollment(**body.model_dump())
    session.add(enrollment)
    await session.commit()
    await session.refresh(enrollment)
    return enrollment_out(enrollment, capacity_warning)


@router.delete("/{enrollment_id}", status_code=204)
async def remove_enrollment(
    enrollment_id: uuid.UUID, ctx: OrgUser, session: SessionDep
) -> None:
    """Remove a client from a batch (§5.5). Tenancy walks up through the client."""
    enrollment = await session.get(Enrollment, enrollment_id)
    if enrollment is None or enrollment.client.org_id != ctx.org.id:
        raise HTTPException(404, detail="Enrollment not found")
    await session.delete(enrollment)
    await session.commit()
