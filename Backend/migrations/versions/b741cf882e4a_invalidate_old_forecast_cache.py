"""Invalidate derived outputs from the old future-window heuristic.

Revision ID: b741cf882e4a
Revises: c79836fb3e1d
Create Date: 2026-10-22
"""
from alembic import op


revision = "b741cf882e4a"
down_revision = "c79836fb3e1d"
branch_labels = None
depends_on = None


def upgrade():
    # These cached categories described no validated future prediction. The
    # source demand_history remains intact and can be reprocessed descriptively.
    op.execute("DELETE FROM predictions")


def downgrade():
    # Deleted rows are derived cache and cannot be reconstructed safely.
    pass
