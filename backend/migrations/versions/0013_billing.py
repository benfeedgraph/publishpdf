"""Billing: credit packs, the bought-credit balance, billing details, saved payment methods,
cancelling a plan and Razorpay webhook events.

payments.kind: 'plan' (a month of a plan, as before) or 'credits' (a credit pack: plan is NULL,
credits is the pack's size). Status gains 'refunded' (Razorpay's refund.processed for the whole
amount) and 'void' (Checkout closed without paying; a later capture still counts it).

tenants.credit_balance: bought credits not used yet, exact like ai_usage.credits. They are used
only after the plan's monthly credits run out and never expire. Every change is one
credit_ledger row (a purchase, a refund taking a pack back, or the part of an AI request
beyond the monthly allowance), each tied to its payment or ai_usage row and unique there, so
one payment or request can never move the balance twice.

tenants.plan_cancelled_at: an admin cancelled the plan; it still runs to plan_paid_through
and then ends as any paid month does.

billing_profiles: the workspace's billing email, name and address, its Razorpay customer id
and its automatic reload choice (on/off, the balance to reload below, the pack). One row per
workspace.

payment_methods: Razorpay's saved tokens for the workspace's Razorpay customer, as Razorpay
lists them: its token id plus what is shown (method, card network and last 4 digits, or the
UPI ID). Never a card number. Which one is the default is kept here (Razorpay has no default).

razorpay_events: the X-Razorpay-Event-Id of each webhook already handled, so a delivery
Razorpay repeats is answered without doing anything again.

Only the payment code (system context) writes these tables; a workspace reads its own rows.

Revision ID: 0013
"""

from alembic import op

from app.rls_sql import ADMIN, SYSTEM, TENANT, app_role

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    app = app_role()
    op.execute("""
        ALTER TABLE tenants ADD COLUMN credit_balance numeric(14, 4) NOT NULL DEFAULT 0 CHECK (credit_balance >= 0);
        ALTER TABLE tenants ADD COLUMN plan_cancelled_at timestamptz;

        ALTER TABLE payments ADD COLUMN kind text NOT NULL DEFAULT 'plan' CHECK (kind IN ('plan', 'credits'));
        ALTER TABLE payments ALTER COLUMN plan DROP NOT NULL;
        ALTER TABLE payments ADD CONSTRAINT payments_kind_plan CHECK ((kind = 'plan') = (plan IS NOT NULL));
        ALTER TABLE payments DROP CONSTRAINT payments_status_check;
        ALTER TABLE payments ADD CONSTRAINT payments_status_check
            CHECK (status IN ('created', 'paid', 'failed', 'refunded', 'void'));
        ALTER TABLE payments ADD COLUMN refund_id text UNIQUE;
        ALTER TABLE payments ADD COLUMN refunded_at timestamptz;

        CREATE TABLE credit_ledger (
            id             bigserial PRIMARY KEY,
            tenant_id      uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            kind           text NOT NULL CHECK (kind IN ('purchase', 'refund', 'usage')),
            credits        numeric(14, 4) NOT NULL,          -- + added, - taken
            balance_after  numeric(14, 4) NOT NULL CHECK (balance_after >= 0),
            payment_id     bigint REFERENCES payments(id) ON DELETE SET NULL,
            ai_usage_id    bigint REFERENCES ai_usage(id) ON DELETE SET NULL,
            created_at     timestamptz NOT NULL DEFAULT now(),
            CHECK ((kind = 'usage') = (ai_usage_id IS NOT NULL))
        );
        CREATE UNIQUE INDEX credit_ledger_payment_once ON credit_ledger(payment_id, kind) WHERE payment_id IS NOT NULL;
        CREATE UNIQUE INDEX credit_ledger_usage_once ON credit_ledger(ai_usage_id) WHERE ai_usage_id IS NOT NULL;
        CREATE INDEX credit_ledger_tenant_at_idx ON credit_ledger(tenant_id, created_at DESC);

        CREATE TABLE billing_profiles (
            tenant_id             uuid PRIMARY KEY REFERENCES tenants(id) ON DELETE CASCADE,
            email                 text,
            name                  text,
            address_line1         text,
            address_line2         text,
            city                  text,
            state                 text,
            postal_code           text,
            country               text,
            razorpay_customer_id  text UNIQUE,
            auto_reload_enabled   boolean NOT NULL DEFAULT false,
            auto_reload_below     integer CHECK (auto_reload_below IS NULL OR auto_reload_below >= 0),
            auto_reload_pack      integer CHECK (auto_reload_pack IS NULL OR auto_reload_pack > 0),
            updated_by            uuid REFERENCES users(id) ON DELETE SET NULL,
            updated_at            timestamptz NOT NULL DEFAULT now()
        );

        CREATE TABLE payment_methods (
            id                    bigserial PRIMARY KEY,
            tenant_id             uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            razorpay_customer_id  text NOT NULL,
            razorpay_token_id     text NOT NULL UNIQUE,
            method                text NOT NULL,
            brand                 text,
            last4                 text CHECK (last4 IS NULL OR last4 ~ '^[0-9]{4}$'),
            vpa                   text,
            expiry_month          smallint,
            expiry_year           smallint,
            recurring             boolean NOT NULL DEFAULT false,
            is_default            boolean NOT NULL DEFAULT false,
            created_at            timestamptz NOT NULL DEFAULT now(),
            updated_at            timestamptz NOT NULL DEFAULT now()
        );
        CREATE UNIQUE INDEX payment_methods_one_default ON payment_methods(tenant_id) WHERE is_default;
        CREATE INDEX payment_methods_tenant_idx ON payment_methods(tenant_id);

        CREATE TABLE razorpay_events (
            event_id     text PRIMARY KEY,
            event        text NOT NULL,
            received_at  timestamptz NOT NULL DEFAULT now()
        );

        ALTER TABLE credit_ledger ENABLE ROW LEVEL SECURITY;
        ALTER TABLE credit_ledger FORCE ROW LEVEL SECURITY;
        ALTER TABLE billing_profiles ENABLE ROW LEVEL SECURITY;
        ALTER TABLE billing_profiles FORCE ROW LEVEL SECURITY;
        ALTER TABLE payment_methods ENABLE ROW LEVEL SECURITY;
        ALTER TABLE payment_methods FORCE ROW LEVEL SECURITY;
        ALTER TABLE razorpay_events ENABLE ROW LEVEL SECURITY;
        ALTER TABLE razorpay_events FORCE ROW LEVEL SECURITY;
    """)
    for table in ("credit_ledger", "billing_profiles", "payment_methods"):
        op.execute(f"""
            CREATE POLICY {table}_read ON {table} FOR SELECT
                USING ({TENANT} OR {ADMIN} OR {SYSTEM});
            CREATE POLICY {table}_write ON {table} FOR ALL
                USING ({SYSTEM}) WITH CHECK ({SYSTEM});
        """)
    op.execute(f"""
        CREATE POLICY razorpay_events_rw ON razorpay_events FOR ALL
            USING ({SYSTEM}) WITH CHECK ({SYSTEM});
    """)
    op.execute(f"GRANT SELECT, INSERT ON credit_ledger TO {app}")          # append-only
    op.execute(f"GRANT USAGE ON SEQUENCE credit_ledger_id_seq TO {app}")
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON billing_profiles TO {app}")
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON payment_methods TO {app}")
    op.execute(f"GRANT USAGE ON SEQUENCE payment_methods_id_seq TO {app}")
    op.execute(f"GRANT SELECT, INSERT ON razorpay_events TO {app}")


def downgrade() -> None:
    # payments is under FORCE ROW LEVEL SECURITY, the owner included: without the system context
    # the DELETE below sees no row, and a credit pack's NULL plan then stops SET NOT NULL
    op.execute("SELECT set_config('app.system', 'on', true)")
    op.execute("""
        DROP TABLE IF EXISTS razorpay_events;
        DROP TABLE IF EXISTS payment_methods;
        DROP TABLE IF EXISTS billing_profiles;
        DROP TABLE IF EXISTS credit_ledger;
        DELETE FROM payments WHERE kind = 'credits' OR status IN ('refunded', 'void');
        ALTER TABLE payments DROP COLUMN IF EXISTS refunded_at;
        ALTER TABLE payments DROP COLUMN IF EXISTS refund_id;
        ALTER TABLE payments DROP CONSTRAINT IF EXISTS payments_status_check;
        ALTER TABLE payments ADD CONSTRAINT payments_status_check CHECK (status IN ('created', 'paid', 'failed'));
        ALTER TABLE payments DROP CONSTRAINT IF EXISTS payments_kind_plan;
        ALTER TABLE payments ALTER COLUMN plan SET NOT NULL;
        ALTER TABLE payments DROP COLUMN IF EXISTS kind;
        ALTER TABLE tenants DROP COLUMN IF EXISTS plan_cancelled_at;
        ALTER TABLE tenants DROP COLUMN IF EXISTS credit_balance;
    """)
