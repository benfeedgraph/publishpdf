"""Paying for a plan with Razorpay: one row per order, and how long the paid plan runs.

payments: one row per Razorpay order a workspace admin opened from Credits & plan. The
amount and the plan's monthly credits are copied from the server's plan table when the
order is made, so what was charged and what was given can always be read back. Status
moves created -> paid (signature checked) or created -> failed (Razorpay's reason kept);
a paid row never changes again. Only the payment code (system context) writes rows; a
workspace reads its own.

tenants.plan_paid_through: the end of the month a payment bought. When it passes, the
workspace goes back to the default plan. NULL = a plan with no end (the default plan, or
one a platform admin assigned).

Revision ID: 0011
"""

from alembic import op

from app.rls_sql import ADMIN, SYSTEM, TENANT, app_role

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    app = app_role()
    op.execute("""
        ALTER TABLE tenants ADD COLUMN plan_paid_through timestamptz;

        CREATE TABLE payments (
            id                   bigserial PRIMARY KEY,
            tenant_id            uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            plan                 text NOT NULL,
            amount_paise         integer NOT NULL CHECK (amount_paise > 0),
            currency             text NOT NULL DEFAULT 'INR',
            credits              integer NOT NULL CHECK (credits >= 0),
            receipt              text NOT NULL,
            razorpay_order_id    text NOT NULL UNIQUE,
            razorpay_payment_id  text UNIQUE,
            status               text NOT NULL DEFAULT 'created' CHECK (status IN ('created', 'paid', 'failed')),
            error_description    text,
            period_start         timestamptz,
            period_end           timestamptz,
            created_by           uuid REFERENCES users(id) ON DELETE SET NULL,
            created_at           timestamptz NOT NULL DEFAULT now(),
            updated_at           timestamptz NOT NULL DEFAULT now(),
            paid_at              timestamptz
        );
        CREATE INDEX payments_tenant_at_idx ON payments(tenant_id, created_at DESC);

        ALTER TABLE payments ENABLE ROW LEVEL SECURITY;
        ALTER TABLE payments FORCE ROW LEVEL SECURITY;
    """)
    op.execute(f"""
        CREATE POLICY payments_read ON payments FOR SELECT
            USING ({TENANT} OR {ADMIN} OR {SYSTEM});
        CREATE POLICY payments_write ON payments FOR ALL
            USING ({SYSTEM}) WITH CHECK ({SYSTEM});
    """)
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON payments TO {app}")
    op.execute(f"GRANT USAGE ON SEQUENCE payments_id_seq TO {app}")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS payments")
    op.execute("ALTER TABLE tenants DROP COLUMN IF EXISTS plan_paid_through")
