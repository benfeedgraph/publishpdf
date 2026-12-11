"""A plan switch booked for the end of the paid month (app.payments, app.plans).

Moving down (Pro to Starter) while a paid month is running doesn't throw that month away: the
new plan's month is paid now and starts when the current one ends. tenants.plan_next is that
plan and plan_next_paid_through the end of its month; app.plans.lapse_if_due puts the workspace
on it when the current month ends, instead of the Free plan.

This was first shipped as a second revision "0019" beside 0019_edition, so Alembic applied only
one of the two on a given database. It is 0020 now, and both statements are idempotent: whichever
0019 a database got, upgrading to 0020 leaves it with both the plan-switch columns and
report_versions.edition.

Revision ID: 0020
"""

from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE tenants ADD COLUMN IF NOT EXISTS plan_next text, "
               "ADD COLUMN IF NOT EXISTS plan_next_paid_through timestamptz")
    # (a database whose "0019" was this migration never got 0019_edition)
    op.execute("""
        ALTER TABLE report_versions ADD COLUMN IF NOT EXISTS edition text
            CONSTRAINT report_versions_edition_check CHECK (edition IN ('web', 'exact'));
    """)


def downgrade() -> None:
    op.execute("ALTER TABLE tenants DROP COLUMN IF EXISTS plan_next, DROP COLUMN IF EXISTS plan_next_paid_through")
