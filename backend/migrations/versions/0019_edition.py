"""How a report's web page looks: its edition (app.editions).

report_versions.edition: 'web' (the page rebuilt as web content: today's edition) or 'exact'
(every PDF page shown exactly as printed, its words as real text over it; a long report split
into a web page per chapter with a sidebar). NULL is 'web': every version made before this
migration keeps the page it has. Chosen per report at upload, alongside build_mode.

Revision ID: 0019
"""

from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE report_versions ADD COLUMN edition text
            CONSTRAINT report_versions_edition_check CHECK (edition IN ('web', 'exact'));
    """)


def downgrade() -> None:
    op.execute("ALTER TABLE report_versions DROP COLUMN IF EXISTS edition")
