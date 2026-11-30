"""drop-route v0.1.2 工作台表

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-01
"""
import sqlalchemy as sa
from alembic import op

from drop_route.adapters.db import Base

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

NEW_TABLES = [
    "batches", "teams", "stops", "route_revisions", "route_stops",
    "route_unassigned", "delivery_receipts", "activity_log", "assistant_drafts",
]


def upgrade() -> None:
    bind = op.get_bind()
    for table in Base.metadata.sorted_tables:
        if table.name in NEW_TABLES:
            table.create(bind, checkfirst=True)
    with op.batch_alter_table("records") as batch:
        batch.alter_column("created_at", type_=sa.String(40), existing_type=sa.DateTime(timezone=True))
        batch.alter_column("updated_at", type_=sa.String(40), existing_type=sa.DateTime(timezone=True))


def downgrade() -> None:
    with op.batch_alter_table("records") as batch:
        batch.alter_column("created_at", type_=sa.DateTime(timezone=True), existing_type=sa.String(40))
        batch.alter_column("updated_at", type_=sa.DateTime(timezone=True), existing_type=sa.String(40))
    bind = op.get_bind()
    for name in reversed(NEW_TABLES):
        Base.metadata.tables[name].drop(bind, checkfirst=True)
