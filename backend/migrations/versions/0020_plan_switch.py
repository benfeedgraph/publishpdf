"""A plan switch booked for the end of the paid month (app.payments, app.plans).

Moving down (Pro to Starter) while a paid month is running doesn't throw that month away: the
new plan's month is paid now and starts when the current one ends. tenants.plan_next is that
plan and plan_next_paid_through the end of its month; app.plans.lapse_if_due puts the workspace
on it when the current month ends, instead of the Free plan.

This was first shipped as a second revision "0019", next to 0019_edition. Alembic keeps only
one revision of a number, so a database that had run either one was marked "0019" and never ran
the other. Both changes are therefore made here if they are missing: the plan columns, and
report_versions.edition (0019_edition) for a database whose "0019" was this one.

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
    op.execute("""
        DO $$ BEGIN
            IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                           WHERE table_schema = current_schema() AND table_name = 'report_versions'
                             AND column_name = 'edition') THEN
                ALTER TABLE report_versions ADD COLUMN edition text
                    CONSTRAINT report_versions_edition_check CHECK (edition IN ('web', 'exact'));
            END IF;
        END $$;
    """)


def downgrade() -> None:
    op.execute("ALTER TABLE tenants DROP COLUMN IF EXISTS plan_next, DROP COLUMN IF EXISTS plan_next_paid_through")
