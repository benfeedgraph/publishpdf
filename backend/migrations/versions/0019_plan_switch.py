"""A plan switch booked for the end of the paid month (app.payments, app.plans).

Moving down (Pro to Starter) while a paid month is running doesn't throw that month away: the
new plan's month is paid now and starts when the current one ends. tenants.plan_next is that
plan and plan_next_paid_through the end of its month; app.plans.lapse_if_due puts the workspace
on it when the current month ends, instead of the Free plan.

Revision ID: 0019
"""

from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE tenants ADD COLUMN plan_next text, ADD COLUMN plan_next_paid_through timestamptz")


def downgrade() -> None:
    op.execute("ALTER TABLE tenants DROP COLUMN plan_next, DROP COLUMN plan_next_paid_through")
