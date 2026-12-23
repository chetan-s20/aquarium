"""Store notification delivery state to survive worker restarts."""
from alembic import op
import sqlalchemy as sa

revision = "1640b1a53b26"
down_revision = "9dac6f81b290"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("alerts", sa.Column("notified_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("alerts", sa.Column("escalated_at", sa.DateTime(timezone=True), nullable=True))


def downgrade():
    with op.batch_alter_table("alerts") as batch:
        batch.drop_column("escalated_at")
        batch.drop_column("notified_at")
