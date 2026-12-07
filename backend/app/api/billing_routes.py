"""Usage and Billing: bought credits (packs through Razorpay), their history and automatic
reload; billing details, transaction history, saved payment methods and cancelling a plan.
Reading is open to every member; buying, editing and cancelling are for workspace admins."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, EmailStr, Field

from app import billing, payments, plans
from app.api.deps import require
from app.tenancy import Context

router = APIRouter(prefix="/api/tenants/{tenant_id}", tags=["billing"])


def _failed(e) -> HTTPException:
    return HTTPException(e.status, e.message)


def _email(request: Request) -> str | None:
    auth = getattr(request.state, "auth", None)
    return auth.user.email if auth else None


# ------------------------------------------------------------------ bought credits


@router.get("/credits")
def get_credits(ctx: Context = Depends(require("report.view"))) -> dict:
    """The bought-credit balance, the packs on sale and the automatic reload choice."""
    return billing.credits(ctx)


@router.get("/credits/history")
def get_credit_history(limit: int = Query(20, ge=1, le=200), offset: int = Query(0, ge=0),
                       ctx: Context = Depends(require("report.view"))) -> dict:
    """Each AI request that used bought credits, newest first."""
    return billing.credit_history(ctx, limit=limit, offset=offset)


class PackIn(BaseModel):
    credits: int = Field(gt=0)


@router.post("/credits/checkout")
def start_pack_checkout(body: PackIn, request: Request, ctx: Context = Depends(require("team.manage"))) -> dict:
    """Open a Razorpay order for a credit pack. Its price comes from the server's CREDIT_PACKS."""
    try:
        return payments.create_pack_order(ctx, body.credits, email=_email(request))
    except payments.PaymentError as e:
        raise _failed(e) from None


class AutoReloadIn(BaseModel):
    enabled: bool
    below: int | None = Field(default=None, ge=0, le=10_000_000)
    pack: int | None = Field(default=None, gt=0)


@router.put("/credits/auto-reload")
def put_auto_reload(body: AutoReloadIn, ctx: Context = Depends(require("team.manage"))) -> dict:
    try:
        return billing.save_auto_reload(ctx, enabled=body.enabled, below=body.below, pack=body.pack)
    except billing.BillingError as e:
        raise _failed(e) from None


# ------------------------------------------------------------------ any order's Checkout result


class CheckoutDoneIn(BaseModel):
    razorpay_order_id: str = Field(pattern=r"^order_[A-Za-z0-9]{1,40}$")
    razorpay_payment_id: str = Field(pattern=r"^pay_[A-Za-z0-9]{1,40}$")
    razorpay_signature: str = Field(max_length=200)


@router.post("/billing/checkout/verify")
def verify_checkout(body: CheckoutDoneIn, ctx: Context = Depends(require("team.manage"))) -> dict:
    """Checkout's success result for a plan month or a pack: the signature is checked, then
    what was bought is given (once)."""
    try:
        out = payments.verify(ctx, body.razorpay_order_id, body.razorpay_payment_id, body.razorpay_signature)
    except payments.PaymentError as e:
        raise _failed(e) from None
    return {**out, "plan_state": plans.state(ctx), "credits": billing.credits(ctx)}


class CheckoutFailedIn(BaseModel):
    razorpay_order_id: str = Field(pattern=r"^order_[A-Za-z0-9]{1,40}$")
    razorpay_payment_id: str | None = Field(default=None, pattern=r"^pay_[A-Za-z0-9]{1,40}$")
    description: str | None = Field(default=None, max_length=2000)


@router.post("/billing/checkout/failed")
def checkout_failed(body: CheckoutFailedIn, ctx: Context = Depends(require("team.manage"))) -> dict:
    try:
        return payments.record_failure(ctx, body.razorpay_order_id, body.razorpay_payment_id, body.description)
    except payments.PaymentError as e:
        raise _failed(e) from None


class CheckoutClosedIn(BaseModel):
    razorpay_order_id: str = Field(pattern=r"^order_[A-Za-z0-9]{1,40}$")


@router.post("/billing/checkout/closed")
def checkout_closed(body: CheckoutClosedIn, ctx: Context = Depends(require("team.manage"))) -> dict:
    """Checkout closed without paying: the order shows as void (a later capture still counts)."""
    try:
        return payments.record_closed(ctx, body.razorpay_order_id)
    except payments.PaymentError as e:
        raise _failed(e) from None


@router.post("/billing/reconcile")
def reconcile_now(ctx: Context = Depends(require("team.manage"))) -> dict:
    """Ask Razorpay now about this workspace's orders nobody settled (waiting longer than
    RAZORPAY_RECONCILE_AFTER_MINUTES, or closed / failed and never checked). The worker does the
    same for every workspace every few minutes."""
    out = payments.reconcile(tenant_id=ctx.require_tenant())
    return {**out, "credits": billing.credits(ctx)}


# ------------------------------------------------------------------ billing


@router.get("/billing/transactions")
def get_transactions(limit: int = Query(5, ge=1, le=200), offset: int = Query(0, ge=0), pending: bool = Query(False),
                     ctx: Context = Depends(require("report.view"))) -> dict:
    """Plan months and credit packs: paid, failed, refunded or void (pending=true: also orders
    still waiting for their payment, status "pending"), newest first, each with its amount,
    date, method (how Razorpay says it was paid) and receipt id."""
    return payments.transactions(ctx, limit=limit, offset=offset, pending=pending)


@router.get("/billing/profile")
def get_profile(ctx: Context = Depends(require("report.view"))) -> dict:
    return billing.profile(ctx)


class ProfileIn(BaseModel):
    email: EmailStr | None = None
    name: str | None = Field(default=None, max_length=120)
    address_line1: str | None = Field(default=None, max_length=200)
    address_line2: str | None = Field(default=None, max_length=200)
    city: str | None = Field(default=None, max_length=100)
    state: str | None = Field(default=None, max_length=100)
    postal_code: str | None = Field(default=None, max_length=20)
    country: str | None = Field(default=None, max_length=60)


@router.put("/billing/profile")
def put_profile(body: ProfileIn, ctx: Context = Depends(require("team.manage"))) -> dict:
    return billing.save_profile(ctx, body.model_dump())


@router.get("/billing/payment-methods")
def get_methods(ctx: Context = Depends(require("report.view"))) -> dict:
    """The payment methods Razorpay saved for this workspace (card network and last 4, or UPI ID)."""
    return billing.methods(ctx)


@router.delete("/billing/payment-methods/{method_id}")
def delete_method(method_id: int, ctx: Context = Depends(require("team.manage"))) -> dict:
    try:
        return billing.remove_method(ctx, method_id)
    except billing.BillingError as e:
        raise _failed(e) from None


@router.post("/billing/payment-methods/{method_id}/default")
def default_method(method_id: int, ctx: Context = Depends(require("team.manage"))) -> dict:
    try:
        return billing.make_default(ctx, method_id)
    except billing.BillingError as e:
        raise _failed(e) from None


@router.post("/plan/cancel")
def cancel_plan(ctx: Context = Depends(require("team.manage"))) -> dict:
    """Stop the plan at the end of its paid month (recorded in the audit log)."""
    try:
        return billing.cancel_plan(ctx)
    except billing.BillingError as e:
        raise _failed(e) from None
