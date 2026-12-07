"""Readable dashboard addresses: /{workspace}/reports/{report}/{step}?version=3&item=12.

tenants.slug: already the workspace's name in addresses (unique). A workspace whose slug is
empty, an id (a uuid), not address-shaped or a word the dashboard uses for its own pages
("admin", "login", ...) gets one made from its name ('-2' on a clash).

reports.slug: the report's name in dashboard addresses, made from its title ("Q2 FY2026
Quarterly results" -> 'q2-fy2026-quarterly-results') when it is created, unique among the
workspace's reports ('-2' on a clash) and kept when the title changes. Existing reports get
one here, oldest first. A deleted report keeps its slug but no longer holds it: the same
title uploaded again may take it.

validation_issues.item_no: an item's number in its version (?item=12). The app numbers each
run's items (an item found again keeps its number); existing items are numbered here, per
run, in the order the review list shows them.

Revision ID: 0016
"""

from alembic import op
from sqlalchemy import text

from app import slugs

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None

PERIOD_LABELS = {"q1": "Q1", "q2": "Q2", "q3": "Q3", "q4": "Q4", "h1": "H1", "h2": "H2", "9m": "9M", "fy": ""}


def upgrade() -> None:
    conn = op.get_bind()
    # every table here is under FORCE ROW LEVEL SECURITY, the owner included
    conn.execute(text("SELECT set_config('app.system', 'on', true)"))

    tenants = conn.execute(text("SELECT id, slug, name FROM tenants ORDER BY created_at, id")).all()
    taken = {t.slug for t in tenants if slugs.workspace_slug_ok(t.slug)}
    for t in tenants:
        if slugs.workspace_slug_ok(t.slug):
            continue
        slug = slugs.workspace_slug(t.name, taken.__contains__)
        taken.add(slug)
        conn.execute(text("UPDATE tenants SET slug = :slug WHERE id = :id"), {"slug": slug, "id": t.id})

    op.execute("""
        ALTER TABLE reports ADD COLUMN slug text
            CHECK (slug IS NULL OR (slug ~ '^[a-z0-9]([a-z0-9-]*[a-z0-9])?$' AND length(slug) <= 80));
    """)
    reports = conn.execute(text("""SELECT id, tenant_id, period, fiscal_year, fiscal_year_label, report_type, deleted_at
                                   FROM reports ORDER BY (deleted_at IS NULL) DESC, created_at, id""")).all()
    held: dict = {}
    for r in reports:
        mine = held.setdefault(r.tenant_id, set())
        label = f"{PERIOD_LABELS.get(r.period, r.period.upper())} {r.fiscal_year_label or f'FY{r.fiscal_year}'}".strip()
        slug = slugs.report_slug(slugs.report_title(label, r.report_type), mine.__contains__)
        if r.deleted_at is None:
            mine.add(slug)
        conn.execute(text("UPDATE reports SET slug = :slug WHERE id = :id"), {"slug": slug, "id": r.id})
    op.execute("""
        CREATE UNIQUE INDEX reports_slug_uq ON reports (tenant_id, slug) WHERE deleted_at IS NULL;
    """)

    op.execute("""
        ALTER TABLE validation_issues ADD COLUMN item_no integer CHECK (item_no IS NULL OR item_no > 0);
        UPDATE validation_issues vi SET item_no = x.n
        FROM (SELECT id, row_number() OVER (PARTITION BY version_id, run_no
                                            ORDER BY severity, page NULLS LAST, check_name, fid, section_id,
                                                     message, id) AS n
              FROM validation_issues) AS x
        WHERE vi.id = x.id;
    """)


def downgrade() -> None:
    op.execute("""
        ALTER TABLE validation_issues DROP COLUMN IF EXISTS item_no;
        DROP INDEX IF EXISTS reports_slug_uq;
        ALTER TABLE reports DROP COLUMN IF EXISTS slug;
    """)
