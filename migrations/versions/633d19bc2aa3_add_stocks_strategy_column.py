"""add stocks.strategy column

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-26
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = '0002'
down_revision: Union[str, None] = '0001'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # batch mode keeps SQLite (table rebuild) and PostgreSQL (plain ALTER) working
    with op.batch_alter_table('stocks') as batch:
        batch.add_column(sa.Column('strategy', sa.String(30), nullable=False,
                                   server_default='scheduled'))


def downgrade() -> None:
    with op.batch_alter_table('stocks') as batch:
        batch.drop_column('strategy')
