import uuid
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal

import sqlalchemy as sa
from fastapi import APIRouter, HTTPException

from app.billing import (
    absorb_carry,
    format_invoice_number,
    generate_missing,
    is_overdue,
    subscription_invoices,
    void_invoice,
)
from app.deps import OrgAdmin, OrgContext, OrgUser, SessionDep
from app.models import (
    Client,
    Invoice,
    InvoiceStatus,
    PaymentMethod,
    Role,
    SubscriptionStatus,
)
from app.routers.common import PAGE_LIMIT_DEFAULT, clamp_limit, get_owned_or_404, next_cursor
from app.schemas import (
    AdHocInvoiceIn,
    GenerateMissingIn,
    GenerateMissingOut,
    InvoiceDocumentOut,
    InvoiceOut,
    InvoicePage,
    InvoiceParty,
    InvoicePatch,
    PaymentCorrection,
    PaymentInfo,
)

router = APIRouter(prefix="/invoices", tags=["invoices"])

InvoiceSort = Literal["issued", "paid", "covers", "number"]


def _invoice_order(sort: InvoiceSort, order: Literal["asc", "desc"]) -> list:
    """ORDER BY for the invoice list. Rows with no value for the key (an unpaid invoice
    under "paid") always sink to the end, whichever direction is chosen."""
    direction = sa.asc if order == "asc" else sa.desc
    if sort == "paid":
        keys = [direction(Invoice.payment_date).nulls_last(), direction(Invoice.issue_date)]
    elif sort == "covers":
        keys = [direction(Invoice.period_start), direction(Invoice.period_end)]
    elif sort == "number":
        # Numbers are PREFIX-YEAR-NNNN; ordering by length first keeps NNNN numeric
        # once the sequence outgrows four digits (…-9999 before …-10000).
        keys = [direction(sa.func.length(Invoice.number)), direction(Invoice.number)]
    else:
        keys = [direction(Invoice.issue_date)]
    # Stable tiebreak so pagination never repeats or skips rows.
    return [*keys, direction(Invoice.created_at), Invoice.id]


# Per subscription: its live invoices' (period_start, number), oldest first.
Chains = dict[uuid.UUID, list[tuple[date, str]]]


async def live_chains(session: SessionDep, subscription_ids: list[uuid.UUID | None]) -> Chains:
    """Every live invoice period per subscription, in order — enough to tell whether an
    invoice is the newest (freely adjustable) and which invoice follows it (overlap)."""
    ids = {i for i in subscription_ids if i is not None}
    if not ids:
        return {}
    rows = await session.execute(
        sa.select(Invoice.subscription_id, Invoice.period_start, Invoice.number)
        .where(Invoice.subscription_id.in_(ids), Invoice.status != InvoiceStatus.void)
        .order_by(Invoice.period_start)
    )
    chains: Chains = {}
    for sub_id, start, number in rows.all():
        chains.setdefault(sub_id, []).append((start, number))
    return chains


def next_in_chain(chains: Chains, invoice: Invoice) -> tuple[date, str] | None:
    """The live invoice that follows this one in its subscription, if any."""
    for start, number in chains.get(invoice.subscription_id, []):
        if start > invoice.period_start:
            return start, number
    return None


def is_admin(ctx: OrgContext) -> bool:
    return ctx.user.role is Role.admin


def invoice_out(
    invoice: Invoice,
    grace_days: int,
    chains: Chains | None = None,
    admin: bool = False,
) -> InvoiceOut:
    out = InvoiceOut.model_validate(invoice)
    out.client_name = invoice.client.name if invoice.client else invoice.bill_to_name
    out.client_name_hint = invoice.client.name_hint if invoice.client else None
    out.service_name = (
        invoice.subscription.service.name
        if invoice.subscription and invoice.subscription.service
        else None
    )
    # An ad-hoc invoice has no service; its own description is the line shown instead.
    out.description = invoice.description
    out.overdue = is_overdue(invoice, grace_days)
    # Mirrors the PATCH/PUT guards, so the UI never offers an action the API would refuse.
    following = next_in_chain(chains, invoice) if chains is not None else None
    if following is not None:
        out.next_period_start, out.next_invoice_number = following
    is_latest = chains is not None and invoice.subscription_id in chains and following is None
    out.can_adjust_period = (
        invoice.subscription_id is not None
        and invoice.status is not InvoiceStatus.void
        # Staff may move only the newest period; an admin may correct any of them,
        # confirming first if the new end runs into the next invoice (§3.8).
        and (is_latest or (admin and chains is not None))
    )
    # One-off invoices are hand-entered: anyone may edit one while due, an admin also
    # once paid. Subscription invoices take their amount from the billing engine.
    # Fixing a mis-keyed payment is an admin's call (§3.8).
    out.can_edit_payment = admin and invoice.status is InvoiceStatus.paid
    out.can_edit = invoice.subscription_id is None and (
        invoice.status is InvoiceStatus.due or (admin and invoice.status is InvoiceStatus.paid)
    )
    # A difference can only be carried forward while the subscription still bills — a
    # paused one counts, since its next bill comes when it resumes.
    out.can_carry_forward = bool(
        invoice.subscription and invoice.subscription.status is not SubscriptionStatus.ended
    )
    return out


@router.get("")
async def list_invoices(
    ctx: OrgUser,
    session: SessionDep,
    status: str | None = None,
    client_id: uuid.UUID | None = None,
    q: str | None = None,
    sort: InvoiceSort = "issued",
    order: Literal["asc", "desc"] = "desc",
    cursor: int = 0,
    limit: int = PAGE_LIMIT_DEFAULT,
) -> InvoicePage:
    limit = clamp_limit(limit)
    base = (
        sa.select(Invoice)
        .outerjoin(Client, Invoice.client_id == Client.id)
        .where(Invoice.org_id == ctx.org.id)
    )
    if client_id is not None:
        base = base.where(Invoice.client_id == client_id)
    if q:
        pattern = f"%{q}%"
        base = base.where(
            sa.or_(
                Invoice.number.ilike(pattern),
                Client.name.ilike(pattern),
                Client.name_hint.ilike(pattern),
                Invoice.bill_to_name.ilike(pattern),
            )
        )

    grace = ctx.org.invoice_grace_days
    if status == "overdue":
        # issue_date + grace < today  ⟺  issue_date < today - grace
        cutoff = date.today() - timedelta(days=grace)
        base = base.where(Invoice.status == InvoiceStatus.due, Invoice.issue_date < cutoff)
    elif status in {"due", "paid", "void"}:
        base = base.where(Invoice.status == InvoiceStatus(status))

    rows = (
        (
            await session.scalars(
                base.order_by(*_invoice_order(sort, order)).offset(cursor).limit(limit + 1)
            )
        )
        .unique()
        .all()
    )

    chains = await live_chains(session, [i.subscription_id for i in rows[:limit]])

    outstanding = await session.scalar(
        sa.select(sa.func.coalesce(sa.func.sum(Invoice.amount), 0)).where(
            Invoice.org_id == ctx.org.id, Invoice.status == InvoiceStatus.due
        )
    )

    return InvoicePage(
        items=[invoice_out(i, grace, chains, is_admin(ctx)) for i in rows[:limit]],
        next_cursor=next_cursor(cursor, limit, len(rows)),
        outstanding_total=Decimal(outstanding or 0),
    )


@router.post("", status_code=201)
async def create_invoice(body: AdHocInvoiceIn, ctx: OrgUser, session: SessionDep) -> InvoiceOut:
    """Raise a one-off invoice against a client — amount and line entered by hand, with
    no subscription behind it (§3.8). Numbered from the org's invoice counter."""
    client = None
    if body.client_id is not None:
        client = await get_owned_or_404(session, Client, body.client_id, ctx.org.id)
    invoice = Invoice(
        number=format_invoice_number(
            ctx.org.invoice_prefix, body.issue_date.year, ctx.org.next_invoice_seq
        ),
        org_id=ctx.org.id,
        client_id=client.id if client else None,
        bill_to_name=None if client else body.bill_to_name,
        bill_to_email=None if client else body.bill_to_email,
        bill_to_phone=None if client else body.bill_to_phone,
        bill_to_address=None if client else body.bill_to_address,
        bill_to_gstin=None if client else body.bill_to_gstin,
        subscription_id=None,
        description=body.description,
        period_label="One-off",
        period_start=body.issue_date,
        period_end=body.issue_date,
        issue_date=body.issue_date,
        amount=body.amount,
        status=InvoiceStatus.due,
    )
    ctx.org.next_invoice_seq += 1
    session.add(invoice)
    await session.commit()
    await session.refresh(invoice)
    return invoice_out(invoice, ctx.org.invoice_grace_days, admin=is_admin(ctx))


@router.put("/{invoice_id}")
async def edit_adhoc_invoice(
    invoice_id: uuid.UUID, body: AdHocInvoiceIn, ctx: OrgUser, session: SessionDep
) -> InvoiceOut:
    """Edit a one-off invoice's line, amount, recipient or date (§3.8). Only ad-hoc
    invoices are editable — a subscription invoice's amount comes from the billing
    engine. Staff may edit one while due; an admin may also correct a paid one (the
    payment record is kept as entered). A voided bill is never rewritten."""
    invoice = await session.get(Invoice, invoice_id)
    if invoice is None or invoice.org_id != ctx.org.id:
        raise HTTPException(404, detail="Invoice not found")
    if invoice.subscription_id is not None:
        raise HTTPException(
            422, detail="Only a one-off invoice can be edited, not a subscription invoice"
        )
    if invoice.status is InvoiceStatus.void:
        raise HTTPException(422, detail="A void invoice cannot be edited")
    if invoice.status is InvoiceStatus.paid and not is_admin(ctx):
        raise HTTPException(403, detail="Only an admin can edit a paid invoice")

    client = None
    if body.client_id is not None:
        client = await get_owned_or_404(session, Client, body.client_id, ctx.org.id)
    invoice.client_id = client.id if client else None
    invoice.bill_to_name = None if client else body.bill_to_name
    invoice.bill_to_email = None if client else body.bill_to_email
    invoice.bill_to_phone = None if client else body.bill_to_phone
    invoice.bill_to_address = None if client else body.bill_to_address
    invoice.bill_to_gstin = None if client else body.bill_to_gstin
    invoice.description = body.description
    invoice.amount = body.amount
    invoice.issue_date = body.issue_date
    invoice.period_start = body.issue_date
    invoice.period_end = body.issue_date
    await session.commit()
    await session.refresh(invoice)
    return invoice_out(invoice, ctx.org.invoice_grace_days, admin=is_admin(ctx))


@router.post("/generate-missing")
async def generate_missing_invoices(
    body: GenerateMissingIn, ctx: OrgUser, session: SessionDep
) -> GenerateMissingOut:
    if body.client_id is not None:
        await get_owned_or_404(session, Client, body.client_id, ctx.org.id)
    created = await generate_missing(session, ctx.org, body.client_id)
    await session.commit()
    return GenerateMissingOut(created=created)


@router.patch("/{invoice_id}")
async def update_invoice(
    invoice_id: uuid.UUID, body: InvoicePatch, ctx: OrgUser, session: SessionDep
) -> InvoiceOut:
    invoice = await session.get(Invoice, invoice_id)
    if invoice is None or invoice.org_id != ctx.org.id:
        raise HTTPException(404, detail="Invoice not found")

    if body.period_end is not None:
        # The period moves in either direction: out, when a client pauses and the
        # extension is goodwill against money already taken; in, when a usage-based
        # plan's deliverables are all delivered and the period can close early. Paid
        # invoices qualify for both — the amount never changes, so nothing about the
        # payment is invalidated. A voided invoice bills nothing, so there is no
        # period to adjust.
        if invoice.status is InvoiceStatus.void:
            raise HTTPException(
                422, detail="A voided invoice bills nothing — its period cannot be adjusted"
            )
        if body.period_end < invoice.period_start:
            raise HTTPException(422, detail="The period cannot end before it starts")
        if invoice.subscription_id is None:
            raise HTTPException(
                422, detail="A one-off invoice has no period — edit its date instead"
            )
        chains = await live_chains(session, [invoice.subscription_id])
        following = next_in_chain(chains, invoice)
        if following is None:
            # The newest period: every later period shifts with it, in whichever
            # direction (§3.8).
            invoice.period_end = body.period_end
            invoice.period_end_adjusted = True
        else:
            # An earlier period is already followed by issued invoices. Staff can't
            # touch it; an admin may correct it in place — later invoices keep their
            # dates, so moving the end past the next start overlaps it, which the admin
            # must acknowledge first (409 until allow_overlap).
            if not is_admin(ctx):
                raise HTTPException(
                    422,
                    detail=(
                        "Only the latest invoice for a subscription can be adjusted — "
                        "ask an admin to correct an earlier one"
                    ),
                )
            next_start, next_number = following
            if body.period_end >= next_start and not body.allow_overlap:
                days = (body.period_end - next_start).days + 1
                raise HTTPException(
                    409,
                    detail=(
                        f"The new end overlaps {next_number}, which starts "
                        f"{next_start:%d %b %Y}, by {days} day{'' if days == 1 else 's'}. "
                        "Save anyway to keep the overlap."
                    ),
                )
            # A correction, not a shift: period_end_adjusted is left as it was so the
            # billing anchor (and every period after this one) stays put.
            invoice.period_end = body.period_end

    if body.status is InvoiceStatus.paid:
        await _record_payment(session, invoice, body)
    elif body.status is InvoiceStatus.void:
        void_invoice(invoice)

    await session.commit()
    chains = await live_chains(session, [invoice.subscription_id])
    return invoice_out(invoice, ctx.org.invoice_grace_days, chains, is_admin(ctx))


async def _record_payment(session: SessionDep, invoice: Invoice, body: InvoicePatch) -> None:
    """Mark an invoice paid, recording what was received and handling any difference.

    Settle (the default) closes the invoice at whatever was paid — a shortfall is
    forgiven, an overpayment kept. Carry-forward instead moves the difference onto the
    subscription's running balance, where the next generated invoice absorbs it: a
    shortfall adds to it, an overpayment credits it (§3.8).
    """
    if invoice.status is InvoiceStatus.paid:
        # Re-recording would carry the difference twice; corrections reverse the old
        # entry first, which only the payment endpoint does.
        raise HTTPException(
            422, detail="This invoice is already paid — correct its payment instead"
        )
    # No amount given means paid in full — the common case, one click.
    paid = body.paid_amount if body.paid_amount is not None else invoice.amount
    _apply_payment(
        invoice,
        paid,
        body.payment_date or date.today(),
        body.payment_method or PaymentMethod.upi,
        body.carry_forward,
    )
    if invoice.difference_carried:
        await _absorb_into_next_due(session, invoice)


async def _absorb_into_next_due(session: SessionDep, invoice: Invoice) -> None:
    """Move the subscription's carried balance onto its next bill still due, if one
    has already been issued; otherwise it waits for the next bill generated (§3.8)."""
    sub = invoice.subscription
    if sub is None or sub.carry_balance == 0:
        return
    absorb_carry(sub, invoice, await subscription_invoices(session, sub.id))


def _apply_payment(
    invoice: Invoice,
    paid: Decimal,
    payment_date: date,
    payment_method: PaymentMethod,
    carry_forward: bool,
) -> None:
    difference = invoice.amount - paid  # positive = shortfall, negative = overpayment

    if difference != 0 and carry_forward:
        sub = invoice.subscription
        if sub is None or sub.status is SubscriptionStatus.ended:
            raise HTTPException(
                422,
                detail=(
                    "This subscription has no future invoice to carry the difference to "
                    "— settle it instead."
                ),
            )
        sub.carry_balance += difference
        invoice.difference_carried = True

    invoice.paid_amount = paid.quantize(Decimal("0.01"))
    # Capture when and how it was paid, defaulting to today by UPI (§3.8).
    invoice.payment_date = payment_date
    invoice.payment_method = payment_method
    invoice.status = InvoiceStatus.paid


@router.put("/{invoice_id}/payment")
async def correct_payment(
    invoice_id: uuid.UUID, body: PaymentCorrection, ctx: OrgAdmin, session: SessionDep
) -> InvoiceOut:
    """Correct a paid invoice's payment entry — amount received, date, mode — when the
    operator keyed it wrong (§3.8). Admin only.

    The old entry is reversed before the new one is applied: a difference it carried
    comes back off the subscription's balance, then the corrected difference is settled
    or carried afresh. If the old difference was already absorbed by a later invoice,
    the reversal lands on the balance and the next invoice picks up the correction, so
    the client's running total still comes out right.
    """
    invoice = await session.get(Invoice, invoice_id)
    if invoice is None or invoice.org_id != ctx.org.id:
        raise HTTPException(404, detail="Invoice not found")
    if invoice.status is not InvoiceStatus.paid:
        raise HTTPException(
            422,
            detail=(
                f"Only a paid invoice's payment can be corrected — this one is {invoice.status}"
            ),
        )

    if invoice.difference_carried:
        old_paid = invoice.paid_amount if invoice.paid_amount is not None else invoice.amount
        if invoice.subscription is not None:
            invoice.subscription.carry_balance -= invoice.amount - old_paid
        invoice.difference_carried = False

    _apply_payment(
        invoice, body.paid_amount, body.payment_date, body.payment_method, body.carry_forward
    )
    # Whatever the correction left on the balance — the reversal, the new difference,
    # or both — lands on the next due bill if there is one.
    await _absorb_into_next_due(session, invoice)
    await session.commit()
    chains = await live_chains(session, [invoice.subscription_id])
    return invoice_out(invoice, ctx.org.invoice_grace_days, chains, admin=True)


@router.get("/{invoice_id}")
async def get_invoice_document(
    invoice_id: uuid.UUID, ctx: OrgUser, session: SessionDep
) -> InvoiceDocumentOut:
    """The full invoice as a document — issuer, bill-to, and what the period covers.

    One request so the printable view renders in a single pass, which matters when the
    browser's print dialog snapshots the page.
    """
    invoice = await session.get(Invoice, invoice_id)
    if invoice is None or invoice.org_id != ctx.org.id:
        raise HTTPException(404, detail="Invoice not found")

    chains = await live_chains(session, [invoice.subscription_id])
    base = invoice_out(invoice, ctx.org.invoice_grace_days, chains, is_admin(ctx))

    client = invoice.client
    sub = invoice.subscription
    service = sub.service if sub else None

    return InvoiceDocumentOut(
        **base.model_dump(),
        currency=ctx.org.currency,
        billing_interval=service.billing_interval if service else None,
        service_description=service.description if service else None,
        pricing_option_name=(sub.pricing_option.name if sub and sub.pricing_option else None),
        issued_by=InvoiceParty(
            name=ctx.org.name,
            address=ctx.org.address,
            email=ctx.org.billing_email,
            phone=ctx.org.phone,
            gstin=ctx.org.gstin,
        ),
        bill_to=(
            InvoiceParty(
                name=client.name,
                company_name=client.company_name,
                address=client.address,
                email=client.email,
                phone=client.phone,
                gstin=client.gstin,
            )
            if client
            else InvoiceParty(
                name=invoice.bill_to_name or "—",
                address=invoice.bill_to_address,
                email=invoice.bill_to_email,
                phone=invoice.bill_to_phone,
                gstin=invoice.bill_to_gstin,
            )
        ),
        payment=PaymentInfo(
            upi_id=ctx.org.upi_id,
            bank_account_name=ctx.org.bank_account_name,
            bank_account_number=ctx.org.bank_account_number,
            bank_ifsc=ctx.org.bank_ifsc,
            bank_name=ctx.org.bank_name,
            show_qr=ctx.org.show_payment_qr,
        ),
        includes=[
            f"{d.quantity} {d.unit} — {d.name}"
            for d in (service.deliverables if service else [])
        ],
    )


@router.delete("/{invoice_id}", status_code=204)
async def delete_invoice(invoice_id: uuid.UUID, ctx: OrgUser, session: SessionDep) -> None:
    """Permanently remove an invoice — only ever a voided one.

    A voided invoice bills nothing and generation already ignores it, so deleting it
    changes no billing coverage; it just clears the audit row from the list. A due
    invoice would only regenerate on the next run (void it first to cancel it), and a
    paid invoice is a record of money received and is never destroyed. Deletion is the
    deliberate second step after a void — cancel, then, if you want it gone, delete.
    """
    invoice = await session.get(Invoice, invoice_id)
    if invoice is None or invoice.org_id != ctx.org.id:
        raise HTTPException(404, detail="Invoice not found")

    if invoice.status is not InvoiceStatus.void:
        raise HTTPException(
            422,
            detail=(
                f"Only a voided invoice can be deleted — this one is {invoice.status}. "
                "Void it first to cancel it."
            ),
        )

    await session.delete(invoice)
    await session.commit()
