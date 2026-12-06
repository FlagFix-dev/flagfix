"""institution location picked from Google Maps

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-06 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0007'
down_revision: Union[str, None] = '0006'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Additive and nullable only: existing institutions keep their typed
    # address untouched and simply have no Google place until their owner
    # picks one on the Profile page. No backfill — guessing a place from
    # free text is exactly the inaccuracy this feature exists to remove.
    op.add_column('organizations', sa.Column('google_place_id', sa.String(length=300), nullable=True))
    op.add_column('organizations', sa.Column('place_name', sa.String(length=300), nullable=True))
    op.add_column('organizations', sa.Column('latitude', sa.Float(), nullable=True))
    op.add_column('organizations', sa.Column('longitude', sa.Float(), nullable=True))
    op.add_column('organizations', sa.Column('google_maps_url', sa.String(length=500), nullable=True))


def downgrade() -> None:
    op.drop_column('organizations', 'google_maps_url')
    op.drop_column('organizations', 'longitude')
    op.drop_column('organizations', 'latitude')
    op.drop_column('organizations', 'place_name')
    op.drop_column('organizations', 'google_place_id')
