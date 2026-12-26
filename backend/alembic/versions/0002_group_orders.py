"""Add group order tables (additive migration only).

Revision ID: 0002_group_orders
Revises: 0001_initial_schema
Create Date: 2026-12-26
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_group_orders"
down_revision: str | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "group_carts",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("host_user_id", sa.String(length=64), nullable=False),
        sa.Column("share_token_hash", sa.String(length=64), nullable=False),
        sa.Column("restaurant_id", sa.String(length=16), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("order_id", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('OPEN', 'PLACED', 'CLOSED', 'EXPIRED')",
            name=op.f("ck_group_carts_valid_status"),
        ),
        sa.ForeignKeyConstraint(
            ["host_user_id"],
            ["users.id"],
            name=op.f("fk_group_carts_host_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["order_id"],
            ["orders.id"],
            name=op.f("fk_group_carts_order_id_orders"),
        ),
        sa.ForeignKeyConstraint(
            ["restaurant_id"],
            ["restaurants.id"],
            name=op.f("fk_group_carts_restaurant_id_restaurants"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_group_carts")),
    )
    op.create_index(
        op.f("ix_group_carts_expires_at"), "group_carts", ["expires_at"], unique=False
    )
    op.create_index(
        op.f("ix_group_carts_host_user_id"), "group_carts", ["host_user_id"], unique=False
    )
    op.create_index(
        op.f("ix_group_carts_share_token_hash"),
        "group_carts",
        ["share_token_hash"],
        unique=True,
    )
    op.create_index(op.f("ix_group_carts_status"), "group_carts", ["status"], unique=False)

    op.create_table(
        "group_members",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("group_cart_id", sa.String(length=64), nullable=False),
        sa.Column("guest_token_hash", sa.String(length=64), nullable=False),
        sa.Column("display_name", sa.String(length=80), nullable=False),
        sa.Column("diet", sa.String(length=20), nullable=False),
        sa.Column("allergens", sa.JSON(), nullable=False),
        sa.Column("is_host", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "diet IN ('veg', 'jain', 'eggetarian', 'nonveg')",
            name=op.f("ck_group_members_valid_diet"),
        ),
        sa.ForeignKeyConstraint(
            ["group_cart_id"],
            ["group_carts.id"],
            name=op.f("fk_group_members_group_cart_id_group_carts"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_group_members")),
    )
    op.create_index(
        op.f("ix_group_members_group_cart_id"),
        "group_members",
        ["group_cart_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_group_members_guest_token_hash"),
        "group_members",
        ["guest_token_hash"],
        unique=True,
    )

    op.create_table(
        "group_cart_items",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("group_cart_id", sa.String(length=64), nullable=False),
        sa.Column("member_id", sa.String(length=64), nullable=False),
        sa.Column("dish_id", sa.String(length=16), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.CheckConstraint("quantity > 0", name=op.f("ck_group_cart_items_positive_quantity")),
        sa.ForeignKeyConstraint(
            ["dish_id"], ["dishes.id"], name=op.f("fk_group_cart_items_dish_id_dishes")
        ),
        sa.ForeignKeyConstraint(
            ["group_cart_id"],
            ["group_carts.id"],
            name=op.f("fk_group_cart_items_group_cart_id_group_carts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["member_id"],
            ["group_members.id"],
            name=op.f("fk_group_cart_items_member_id_group_members"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_group_cart_items")),
        sa.UniqueConstraint(
            "group_cart_id",
            "member_id",
            "dish_id",
            name=op.f("uq_group_cart_items_group_member_dish"),
        ),
    )
    op.create_index(
        op.f("ix_group_cart_items_group_cart_id"),
        "group_cart_items",
        ["group_cart_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_group_cart_items_member_id"),
        "group_cart_items",
        ["member_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_group_cart_items_member_id"), table_name="group_cart_items")
    op.drop_index(op.f("ix_group_cart_items_group_cart_id"), table_name="group_cart_items")
    op.drop_table("group_cart_items")
    op.drop_index(op.f("ix_group_members_guest_token_hash"), table_name="group_members")
    op.drop_index(op.f("ix_group_members_group_cart_id"), table_name="group_members")
    op.drop_table("group_members")
    op.drop_index(op.f("ix_group_carts_status"), table_name="group_carts")
    op.drop_index(op.f("ix_group_carts_share_token_hash"), table_name="group_carts")
    op.drop_index(op.f("ix_group_carts_host_user_id"), table_name="group_carts")
    op.drop_index(op.f("ix_group_carts_expires_at"), table_name="group_carts")
    op.drop_table("group_carts")
