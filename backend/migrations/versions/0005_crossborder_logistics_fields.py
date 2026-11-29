"""Cross-border logistics fields: product margin rate and order tracking attributes."""

from alembic import op
import sqlalchemy as sa


revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("products", sa.Column("margin_rate", sa.Float(), nullable=False, server_default="0.3"))
    op.add_column("store_orders", sa.Column("tracking_no", sa.String(length=40), nullable=False, server_default="", index=True))
    op.add_column("store_orders", sa.Column("carrier", sa.String(length=40), nullable=False, server_default=""))
    op.add_column("store_orders", sa.Column("destination_country", sa.String(length=2), nullable=False, server_default="US"))
    op.add_column("store_orders", sa.Column("currency", sa.String(length=3), nullable=False, server_default="USD"))


def downgrade():
    op.drop_column("store_orders", "currency")
    op.drop_column("store_orders", "destination_country")
    op.drop_column("store_orders", "carrier")
    op.drop_column("store_orders", "tracking_no")
    op.drop_column("products", "margin_rate")
