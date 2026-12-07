"""Rejected Razorpay webhooks, counted instead of audited one by one.

razorpay_webhook_rejections: how many webhook deliveries were refused (bad or missing
X-Razorpay-Signature) per reason in each 10-minute window. Nothing from the request is kept (no
body, no headers). When a window has closed, its count becomes ONE audit_log row
(payment.webhook_rejected, with the reason and the count) and the counter row is removed, so
unsigned requests can't grow the audit log by more than one row per reason per window.

Revision ID: 0015
"""

from alembic import op

from app.rls_sql import SYSTEM, app_role

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE razorpay_webhook_rejections (
            reason        text NOT NULL,
            window_start  timestamptz NOT NULL,
            count         integer NOT NULL CHECK (count > 0),
            last_at       timestamptz NOT NULL,
            PRIMARY KEY (reason, window_start)
        );
        ALTER TABLE razorpay_webhook_rejections ENABLE ROW LEVEL SECURITY;
        ALTER TABLE razorpay_webhook_rejections FORCE ROW LEVEL SECURITY;
    """)
    op.execute(f"""
        CREATE POLICY razorpay_webhook_rejections_rw ON razorpay_webhook_rejections FOR ALL
            USING ({SYSTEM}) WITH CHECK ({SYSTEM});
    """)
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON razorpay_webhook_rejections TO {app_role()}")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS razorpay_webhook_rejections")
