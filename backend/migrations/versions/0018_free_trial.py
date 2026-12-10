"""The free trial: when each workspace's trial started (app.trial).

tenants.trial_started_at: a new workspace's trial starts when it is made. A workspace that
exists before this migration starts its 7-day trial now, so nobody already on the Free plan is
locked out the moment the trial rules go live.

Revision ID: 0018
"""

from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE tenants ADD COLUMN trial_started_at timestamptz NOT NULL DEFAULT now()")


def downgrade() -> None:
    op.execute("ALTER TABLE tenants DROP COLUMN trial_started_at")
