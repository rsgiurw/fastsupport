"""Carrier claim case management fields on claim_tickets."""

from alembic import op
import sqlalchemy as sa


revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("claim_tickets", sa.Column("carrier_case_no", sa.String(length=60), nullable=False, server_default=""))
    op.add_column("claim_tickets", sa.Column("carrier_channel", sa.String(length=40), nullable=False, server_default=""))
    op.add_column("claim_tickets", sa.Column("carrier_submitted_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("claim_tickets", sa.Column("carrier_deadline", sa.DateTime(timezone=True), nullable=True))
    op.add_column("claim_tickets", sa.Column("carrier_status", sa.String(length=20), nullable=False, server_default="not_submitted"))
    op.add_column("claim_tickets", sa.Column("recovered_cents", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("claim_tickets", sa.Column("follow_ups", sa.JSON(), nullable=False, server_default="[]"))
    op.create_index("ix_claim_tickets_carrier_status", "claim_tickets", ["carrier_status"])


def downgrade():
    op.drop_index("ix_claim_tickets_carrier_status", table_name="claim_tickets")
    op.drop_column("claim_tickets", "follow_ups")
    op.drop_column("claim_tickets", "recovered_cents")
    op.drop_column("claim_tickets", "carrier_status")
    op.drop_column("claim_tickets", "carrier_deadline")
    op.drop_column("claim_tickets", "carrier_submitted_at")
    op.drop_column("claim_tickets", "carrier_channel")
    op.drop_column("claim_tickets", "carrier_case_no")
