"""Workspace names that read as names, without breaking a preview link already shared.

tenants.slug: already the workspace's name in addresses (unique) and its preview site's name
(<platform>/sites/<slug>/, or the preview host). A workspace whose slug is empty, an id (a
uuid), not address-shaped or a word the dashboard uses for its own pages ("admin", "login", ...)
gets one made from its name ('-2' on a clash).

tenant_slug_aliases: the slug such a workspace had before. Its preview site keeps answering
there with a 301 to the same page under the new name (app.public), so a preview link sent out
before this migration still opens. An old slug is never a slug a workspace can be given (it is
an id, a page name or not address-shaped), so it can't come to name another workspace's site.
Only the system context (the public site server, migrations) reads or writes it.

Downgrade gives each workspace its old slug back (when no other workspace has taken it since).

Revision ID: 0017
"""

from alembic import op
from sqlalchemy import text

from app import slugs
from app.rls_sql import ADMIN, SYSTEM, app_role

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE tenant_slug_aliases (
            slug        text PRIMARY KEY,
            tenant_id   uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            created_at  timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX tenant_slug_aliases_tenant_idx ON tenant_slug_aliases(tenant_id);
        ALTER TABLE tenant_slug_aliases ENABLE ROW LEVEL SECURITY;
        ALTER TABLE tenant_slug_aliases FORCE ROW LEVEL SECURITY;
    """)
    op.execute(f"""
        CREATE POLICY tenant_slug_aliases_read ON tenant_slug_aliases FOR SELECT USING ({ADMIN} OR {SYSTEM});
        CREATE POLICY tenant_slug_aliases_write ON tenant_slug_aliases FOR ALL USING ({SYSTEM}) WITH CHECK ({SYSTEM});
    """)
    op.execute(f"GRANT SELECT ON tenant_slug_aliases TO {app_role()}")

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
        if t.slug:
            conn.execute(text("INSERT INTO tenant_slug_aliases (slug, tenant_id) VALUES (:old, :id) "
                              "ON CONFLICT (slug) DO NOTHING"), {"old": t.slug, "id": t.id})


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(text("SELECT set_config('app.system', 'on', true)"))
    conn.execute(text("""
        UPDATE tenants t SET slug = a.slug
        FROM (SELECT DISTINCT ON (tenant_id) tenant_id, slug FROM tenant_slug_aliases
              ORDER BY tenant_id, created_at DESC) AS a
        WHERE t.id = a.tenant_id AND NOT EXISTS (SELECT 1 FROM tenants o WHERE o.slug = a.slug)
    """))
    op.execute("DROP TABLE IF EXISTS tenant_slug_aliases")
