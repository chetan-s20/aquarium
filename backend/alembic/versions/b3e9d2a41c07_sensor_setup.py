"""Sensor setup: which board line feeds each sensor, calibration points, the board's last lines

Revision ID: b3e9d2a41c07
Revises: 92be7bbac19c
Create Date: 2026-12-03 14:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b3e9d2a41c07'
down_revision: Union[str, None] = '92be7bbac19c'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('sensors', sa.Column('source_label', sa.String(length=120), nullable=True))
    op.add_column('sensors', sa.Column('raw_unit', sa.String(length=20), nullable=True))
    op.add_column('calibrations', sa.Column('points', sa.JSON(), nullable=True))
    op.add_column('devices', sa.Column('board_lines', sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('devices') as b:  # batch mode: SQLite cannot drop columns in place
        b.drop_column('board_lines')
    with op.batch_alter_table('calibrations') as b:
        b.drop_column('points')
    with op.batch_alter_table('sensors') as b:
        b.drop_column('raw_unit')
        b.drop_column('source_label')
