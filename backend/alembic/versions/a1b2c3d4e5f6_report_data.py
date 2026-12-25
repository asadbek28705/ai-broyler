"""report_data: hisobot rasmlaridan o'qilgan to'liq ma'lumot

Revision ID: a1b2c3d4e5f6
Revises: fce30cc490dd
Create Date: 2026-12-25 20:00:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "a1b2c3d4e5f6"
down_revision: Union[str, Sequence[str], None] = "fce30cc490dd"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "report_data",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("for_date", sa.Date(), nullable=False),
        sa.Column("kind", sa.String(40), nullable=False),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("employee_id", sa.Integer(), sa.ForeignKey("employees.id", name="fk_report_data_employee_id_employees"), nullable=True),
        sa.Column("department_id", sa.Integer(), sa.ForeignKey("departments.id", name="fk_report_data_department_id_departments"), nullable=True),
        sa.Column("tg_chat_id", sa.BigInteger(), nullable=True),
        sa.Column("tg_message_id", sa.BigInteger(), nullable=True),
        sa.Column("columns", sa.Text(), nullable=False),
        sa.Column("rows", sa.Text(), nullable=False),
        sa.Column("totals", sa.Text(), nullable=True),
        sa.Column("check_note", sa.Text(), nullable=True),
        sa.Column("media_path", sa.String(300), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_report_data"),
    )
    op.create_index("ix_report_data_for_date", "report_data", ["for_date"])


def downgrade() -> None:
    op.drop_index("ix_report_data_for_date", table_name="report_data")
    op.drop_table("report_data")
