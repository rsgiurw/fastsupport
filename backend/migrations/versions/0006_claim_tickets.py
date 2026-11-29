"""Claim tickets for logistics anomaly compensation workflow."""

from alembic import op
import sqlalchemy as sa


revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "claim_tickets",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("claim_no", sa.String(length=30), nullable=False, unique=True),
        sa.Column("workspace_id", sa.String(length=80), nullable=False),
        sa.Column("ticket_id", sa.String(length=36), nullable=True),
        sa.Column("order_id", sa.String(length=36), nullable=False),
        sa.Column("order_no", sa.String(length=30), nullable=False),
        sa.Column("tracking_no", sa.String(length=40), nullable=False, server_default=""),
        sa.Column("carrier", sa.String(length=40), nullable=False, server_default=""),
        sa.Column("destination_country", sa.String(length=2), nullable=False, server_default="US"),
        sa.Column("customer_name", sa.String(length=100), nullable=False, server_default=""),
        sa.Column("customer_tier", sa.String(length=20), nullable=False, server_default="standard"),
        sa.Column("anomaly", sa.String(length=40), nullable=False, server_default="normal"),
        sa.Column("claim_type", sa.String(length=40), nullable=False, server_default="none"),
        sa.Column("claim_type_label", sa.String(length=60), nullable=False, server_default=""),
        sa.Column("amount_cents", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("currency", sa.String(length=3), nullable=False, server_default="USD"),
        sa.Column("requires_approval", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("rule_id", sa.String(length=60), nullable=False, server_default=""),
        sa.Column("rationale", sa.Text(), nullable=False, server_default=""),
        sa.Column("assessment", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("source", sa.String(length=20), nullable=False, server_default="patrol"),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="registered"),
        sa.Column("executed_action", sa.String(length=200), nullable=False, server_default=""),
        sa.Column("executed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("approved_by", sa.String(length=100), nullable=False, server_default=""),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_claim_tickets_workspace_id", "claim_tickets", ["workspace_id"])
    op.create_index("ix_claim_tickets_order_no", "claim_tickets", ["order_no"])
    op.create_index("ix_claim_tickets_status", "claim_tickets", ["status"])


def downgrade():
    op.drop_index("ix_claim_tickets_status", table_name="claim_tickets")
    op.drop_index("ix_claim_tickets_order_no", table_name="claim_tickets")
    op.drop_index("ix_claim_tickets_workspace_id", table_name="claim_tickets")
    op.drop_table("claim_tickets")
