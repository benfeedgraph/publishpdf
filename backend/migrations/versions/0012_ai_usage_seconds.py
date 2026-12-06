"""How long a model request took.

ai_usage.seconds: the wall-clock seconds of the AI work one ledger row stands for (a v2 build's
reading of the PDF's pages records one row with the model, its tokens and its seconds). NULL:
not measured (every row written before this, and features that don't record it).

Revision ID: 0012
"""

from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE ai_usage ADD COLUMN seconds numeric(10, 2) CHECK (seconds IS NULL OR seconds >= 0);
    """)


def downgrade() -> None:
    op.execute("""
        ALTER TABLE ai_usage DROP COLUMN IF EXISTS seconds;
    """)
