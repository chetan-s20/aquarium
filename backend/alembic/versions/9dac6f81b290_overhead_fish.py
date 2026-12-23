"""Tank width for overhead tracking and operator-confirmed fish species."""
from alembic import op
import sqlalchemy as sa

revision = "9dac6f81b290"
down_revision = "b3e9d2a41c07"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("tanks", sa.Column("width_cm", sa.Float(), nullable=True))
    op.add_column("fish", sa.Column("species", sa.String(120), nullable=True))


def downgrade():
    with op.batch_alter_table("fish") as batch:
        batch.drop_column("species")
    with op.batch_alter_table("tanks") as batch:
        batch.drop_column("width_cm")
