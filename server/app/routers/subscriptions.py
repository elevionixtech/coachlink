import uuid
from datetime import date
from decimal import Decimal

import sqlalchemy as sa
from fastapi import APIRouter, HTTPException

from app.billing import void_invoice
from app.deps import OrgUser, SessionDep
from app.models import (
    Enrollment,
    Invoice,
    InvoiceStatus,
    Service,
    Subscription,
    SubscriptionStatus,
    batch_service,
)
from app.routers.clients import _check_option_priced, subscription_out
from app.routers.common import get_owned_or_404
from app.schemas import PauseIn, ResumeIn, SubscriptionIn, SubscriptionOut, SubscriptionPatch

router = APIRouter(prefix="/subscriptions", tags=["subscriptions"])


async def _owned_sub(
    session: SessionDep, subscription_id: uuid.UUID, org_id: uuid.UUID
) -> Subscription:
    sub = await session.get(Subscription, subscription_id)
    # Tenancy walks up through the client (child tables carry no org_id, §5.6).
    if sub is None or sub.client.org_id != org_id:
        raise HTTPException(404, detail="Subscription not found")
    return sub


@router.patch("/{subscription_id}")
async def update_subscription(
    subscription_id: uuid.UUID, body: SubscriptionPatch, ctx: OrgUser, session: SessionDep
) -> SubscriptionOut:
    sub = await _owned_sub(session, subscription_id, ctx.org.id)
    if body.status is SubscriptionStatus.paused or (
        sub.status is SubscriptionStatus.paused and body.status is SubscriptionStatus.active
    ):
        raise HTTPException(
            422, detail="Use pause and resume to put a subscription on hold or take it off"
        )
    ending = (
        sub.status is not SubscriptionStatus.ended and body.status is SubscriptionStatus.ended
    )
    sub.status = body.status
    if ending:
        sub.paused_on = None
    removed = await _drop_unqualified_enrollments(session, sub) if ending else []
    await session.commit()
    out = subscription_out(sub)
    out.removed_from_batches = removed
    return out


@router.post("/{subscription_id}/pause")
async def pause_subscription(
    subscription_id: uuid.UUID, body: PauseIn, ctx: OrgUser, session: SessionDep
) -> SubscriptionOut:
    """Put a subscription on hold until resumed (§3.7). No bills are generated while
    paused, and a still-due bill for a period starting on or after the pause date is
    voided, since it bills time the client is away. The current period isn't extended,
    and the client keeps their batch seat."""
    sub = await _owned_sub(session, subscription_id, ctx.org.id)
    if sub.status is not SubscriptionStatus.active:
        raise HTTPException(
            422, detail=f"Only an active subscription can be paused — this one is {sub.status}"
        )
    paused_on = body.paused_on or date.today()
    if paused_on > date.today():
        raise HTTPException(422, detail="A pause can't start in the future — pause on the day")
    if paused_on < sub.start_date:
        raise HTTPException(422, detail="A pause can't start before the subscription does")

    ahead = (
        await session.scalars(
            sa.select(Invoice)
            .where(
                Invoice.subscription_id == sub.id,
                Invoice.status == InvoiceStatus.due,
                Invoice.period_start >= paused_on,
            )
            .order_by(Invoice.period_start)
        )
    ).all()
    for inv in ahead:
        void_invoice(inv)

    sub.status = SubscriptionStatus.paused
    sub.paused_on = paused_on
    await session.commit()
    out = subscription_out(sub)
    out.voided_invoices = [i.number for i in ahead]
    return out


@router.post("/{subscription_id}/resume")
async def resume_subscription(
    subscription_id: uuid.UUID, body: ResumeIn, ctx: OrgUser, session: SessionDep
) -> SubscriptionOut:
    """Take a subscription off hold (§3.7). Billing restarts from the resume date — the
    next bill's period starts that day — unless the client resumes inside a period
    already billed, in which case billing simply carries on from the next period."""
    sub = await _owned_sub(session, subscription_id, ctx.org.id)
    if sub.status is not SubscriptionStatus.paused:
        raise HTTPException(422, detail="This subscription isn't paused")
    resumed_on = body.resumed_on or date.today()
    if sub.paused_on and resumed_on < sub.paused_on:
        raise HTTPException(422, detail="It can't resume before the pause began")

    billed_to = await session.scalar(
        sa.select(sa.func.max(Invoice.period_end)).where(
            Invoice.subscription_id == sub.id, Invoice.status != InvoiceStatus.void
        )
    )
    if billed_to is None or resumed_on > billed_to:
        sub.billing_restart = resumed_on
    sub.status = SubscriptionStatus.active
    sub.paused_on = None
    await session.commit()
    return subscription_out(sub)


async def _drop_unqualified_enrollments(session: SessionDep, sub: Subscription) -> list[str]:
    """Ending a subscription takes the client out of any batch it was their ticket into
    (§5.5): a batch listing this service, unless another active or paused subscription
    of theirs still matches one of that batch's services (a paused one keeps its seat).
    Open (serviceless) batches never depended on a subscription, so those enrollments
    stay. Returns the batch names."""
    other_services = sa.select(Subscription.service_id).where(
        Subscription.client_id == sub.client_id,
        Subscription.status.in_([SubscriptionStatus.active, SubscriptionStatus.paused]),
        Subscription.id != sub.id,
    )
    requires_this = sa.exists().where(
        batch_service.c.batch_id == Enrollment.batch_id,
        batch_service.c.service_id == sub.service_id,
    )
    still_covered = sa.exists().where(
        batch_service.c.batch_id == Enrollment.batch_id,
        batch_service.c.service_id.in_(other_services),
    )
    doomed = (
        (
            await session.scalars(
                sa.select(Enrollment).where(
                    Enrollment.client_id == sub.client_id, requires_this, ~still_covered
                )
            )
        )
        .unique()
        .all()
    )
    names = [e.batch.name for e in doomed]
    for e in doomed:
        await session.delete(e)
    return names


@router.put("/{subscription_id}")
async def edit_subscription(
    subscription_id: uuid.UUID, body: SubscriptionIn, ctx: OrgUser, session: SessionDep
) -> SubscriptionOut:
    """Edit a subscription's service, start date, pricing option or discount. Affects
    future invoice generation only — already-issued invoices keep their stored amount
    (§3.7). Same option-eligibility rule as creating one."""
    sub = await _owned_sub(session, subscription_id, ctx.org.id)

    service = await get_owned_or_404(session, Service, body.service_id, ctx.org.id)
    data = body.model_dump()
    if body.pricing_option_id is not None:
        await _check_option_priced(session, ctx.org.id, service, body.pricing_option_id)
        # The option sets the price outright, so never store a discount that is ignored.
        data["discount_pct"] = Decimal("0")

    for key, value in data.items():
        setattr(sub, key, value)
    await session.commit()
    await session.refresh(sub)
    return subscription_out(sub)
