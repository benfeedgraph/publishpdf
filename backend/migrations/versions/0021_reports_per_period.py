"""More than one report of the same year, period and type (app.reports.create_version).

A workspace could have only one report per year, period and type (reports_active_period_uq), so
an upload of the same period became the next version of that report whether or not it was the
same document: two brochures uploaded for "FY2026" were one report, the list showed only the
newest, and deleting it deleted both. Each upload is now a report of its own unless the person
chooses to add it as the next version of one. Their web addresses were already kept apart
(reports.unique_site_path), and their slugs too (reports_slug_uq).

Downgrading puts the rule back only while no two live reports share a period (delete or merge
those first to have it back).

Revision ID: 0021
"""

from alembic import op

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("DROP INDEX IF EXISTS reports_active_period_uq")
    # (still looked up by period: the one-step upload API files a PDF under its period's report)
    op.execute("CREATE INDEX IF NOT EXISTS reports_period_idx ON reports (tenant_id, fiscal_year, period, report_type) "
               "WHERE deleted_at IS NULL")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS reports_period_idx")
    # (only while no two live reports share a period: the rule can't hold over data that breaks it.
    # Every workspace's reports are looked at: row security lets the system context see them all.)
    op.execute("SELECT set_config('app.system', 'on', true)")
    op.execute("""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM reports WHERE deleted_at IS NULL
                           GROUP BY tenant_id, fiscal_year, period, report_type HAVING count(*) > 1) THEN
                CREATE UNIQUE INDEX IF NOT EXISTS reports_active_period_uq
                    ON reports (tenant_id, fiscal_year, period, report_type) WHERE deleted_at IS NULL;
            ELSE
                RAISE NOTICE 'reports_active_period_uq not restored: two live reports share a period';
            END IF;
        END $$;
    """)
