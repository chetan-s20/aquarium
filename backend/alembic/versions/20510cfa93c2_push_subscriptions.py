"""Store account-linked browser push subscriptions and deliveries."""
from alembic import op
import sqlalchemy as sa

revision = "20510cfa93c2"
down_revision = "1640b1a53b26"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("push_subscriptions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("endpoint", sa.String(1800), nullable=False, unique=True),
        sa.Column("keys", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False))
    op.create_index("ix_push_subscriptions_user_id", "push_subscriptions", ["user_id"])
    op.create_table("push_deliveries",
        sa.Column("subscription_id", sa.String(36), sa.ForeignKey("push_subscriptions.id"), primary_key=True),
        sa.Column("alert_id", sa.String(36), sa.ForeignKey("alerts.id"), primary_key=True),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=False))


def downgrade():
    op.drop_table("push_deliveries")
    op.drop_table("push_subscriptions")
