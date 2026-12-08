"""Payments: how each was paid, unique receipts, reconciliation, and webhook events keyed by
what they are about.

payments.method: how Razorpay says the payer paid (card, upi, netbanking, wallet, ...), from the
payment itself (Checkout's verified result, a webhook, or reconciliation). NULL until known.

payments.checked_at: when reconciliation last asked Razorpay about the order. An order still
waiting ('created') is asked again every RAZORPAY_RECONCILE_AFTER_MINUTES; a closed ('void') or
failed one is asked once, in case a payment went through after all.

payments.receipt is unique: each order gets its own receipt id.

razorpay_events.object_id: the payment (payment.captured, payment.failed, order.paid) or refund
(refund.processed) an event is about. One event of a kind is handled per payment or refund, even
when Razorpay sends it again under a new event id.

Revision ID: 0014
"""

from alembic import op

from app.rls_sql import app_role

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE payments ADD COLUMN method text;
        ALTER TABLE payments ADD COLUMN checked_at timestamptz;
        CREATE UNIQUE INDEX payments_receipt_once ON payments(receipt);
        CREATE INDEX payments_unsettled_idx ON payments(created_at) WHERE status IN ('created', 'void', 'failed');

        ALTER TABLE razorpay_events ADD COLUMN object_id text;
        CREATE UNIQUE INDEX razorpay_events_object_once ON razorpay_events(event, object_id) WHERE object_id IS NOT NULL;
    """)
    # The runtime role may only fill in what an event was about (nothing else of an event changes).
    op.execute(f"GRANT UPDATE (object_id) ON razorpay_events TO {app_role()}")


def downgrade() -> None:
    op.execute(f"REVOKE UPDATE (object_id) ON razorpay_events FROM {app_role()}")
    op.execute("""
        DROP INDEX IF EXISTS razorpay_events_object_once;
        ALTER TABLE razorpay_events DROP COLUMN IF EXISTS object_id;
        DROP INDEX IF EXISTS payments_unsettled_idx;
        DROP INDEX IF EXISTS payments_receipt_once;
        ALTER TABLE payments DROP COLUMN IF EXISTS checked_at;
        ALTER TABLE payments DROP COLUMN IF EXISTS method;
    """)
