"""platform_hardening_and_action_meta

Revision ID: c4e8f9a1b2d3
Revises: bbd1124480e1
Create Date: 2026-12-20 20:35:00.000000

包含：
1. action_types.target_object_type_codes（并自动回填历史动作关联对象编码）
2. knowledge_documents.active_version / latest_version & knowledge_chunks.chunk_version（双版本零中断更新）
3. workflow_triggers.ignore_agent_events（默认忽略 Agent 自身变更防事件死循环）
4. ontology_events.trigger_depth / trigger_chain / dispatch_status（防死循环接力棒 + Transactional Outbox）
5. agent_feedbacks 表（用户显式点赞/点踩反馈双写兜底）
"""
import json
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "c4e8f9a1b2d3"
down_revision: Union[str, Sequence[str], None] = "bbd1124480e1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _backfill_action_target_object_types() -> None:
    """为存量 ActionType 自动从 operations + link_types + input_schema.ref_object_type_code 推导 target_object_type_codes"""
    conn = op.get_bind()

    obj_types = conn.execute(
        sa.text("SELECT id, tenant_id, code FROM object_types")
    ).fetchall()
    obj_id_to_code = {str(r[0]): r[2] for r in obj_types}

    link_types = conn.execute(
        sa.text("SELECT tenant_id, code, source_type_id, target_type_id FROM link_types")
    ).fetchall()
    link_map: dict[tuple[str, str], tuple[str | None, str | None]] = {}
    for tenant_id, code, src_id, tgt_id in link_types:
        link_map[(str(tenant_id), code)] = (
            obj_id_to_code.get(str(src_id)),
            obj_id_to_code.get(str(tgt_id)),
        )

    actions = conn.execute(
        sa.text("SELECT id, tenant_id, input_schema, operations FROM action_types")
    ).fetchall()
    for action_id, tenant_id, input_schema, operations in actions:
        codes: list[str] = []
        seen: set[str] = set()

        def _add(code: str | None) -> None:
            if code and code not in seen:
                seen.add(code)
                codes.append(code)

        for op_item in operations or []:
            if not isinstance(op_item, dict):
                continue
            _add(op_item.get("object_type_code"))
            lt_code = op_item.get("link_type_code")
            if lt_code:
                pair = link_map.get((str(tenant_id), lt_code))
                if pair:
                    _add(pair[0])
                    _add(pair[1])

        for prop in input_schema or []:
            if isinstance(prop, dict):
                _add(prop.get("ref_object_type_code"))

        if codes:
            conn.execute(
                sa.text(
                    "UPDATE action_types SET target_object_type_codes = CAST(:codes AS jsonb) WHERE id = :aid"
                ),
                {"codes": json.dumps(codes, ensure_ascii=False), "aid": action_id},
            )


def upgrade() -> None:
    # 1. action_types.target_object_type_codes
    op.add_column(
        "action_types",
        sa.Column(
            "target_object_type_codes",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
            comment="该动作关联的目标对象类型编码列表（便于 search_actions 按对象类型精确检索）",
        ),
    )
    _backfill_action_target_object_types()

    # 2. knowledge_documents & knowledge_chunks 双版本列
    op.add_column(
        "knowledge_documents",
        sa.Column("active_version", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.add_column(
        "knowledge_documents",
        sa.Column("latest_version", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.add_column(
        "knowledge_chunks",
        sa.Column("chunk_version", sa.Integer(), server_default=sa.text("1"), nullable=False),
    )
    # 回填已有分块文档的 active_version / latest_version = 1
    op.execute(
        """
        UPDATE knowledge_documents d
        SET active_version = 1, latest_version = 1
        WHERE d.status = 'ready'
           OR EXISTS (SELECT 1 FROM knowledge_chunks c WHERE c.document_id = d.id)
        """
    )
    op.drop_constraint("uq_knowledge_chunks_doc_idx", "knowledge_chunks", type_="unique")
    op.create_unique_constraint(
        "uq_knowledge_chunks_doc_ver_idx",
        "knowledge_chunks",
        ["document_id", "chunk_version", "chunk_index"],
    )
    op.create_index(
        "ix_knowledge_chunks_doc_ver_idx",
        "knowledge_chunks",
        ["tenant_id", "document_id", "chunk_version", "chunk_index"],
        unique=False,
    )

    # 3. workflow_triggers.ignore_agent_events
    op.add_column(
        "workflow_triggers",
        sa.Column(
            "ignore_agent_events",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
            comment="是否默认忽略由 Agent/Workflow 自身产生的变更事件，防止死循环",
        ),
    )

    # 4. ontology_events 防死循环接力棒 + Outbox
    op.add_column(
        "ontology_events",
        sa.Column("trigger_depth", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.add_column(
        "ontology_events",
        sa.Column(
            "trigger_chain",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )
    op.add_column(
        "ontology_events",
        sa.Column(
            "dispatch_status",
            sa.String(length=16),
            server_default=sa.text("'pending'"),
            nullable=False,
        ),
    )
    # 历史事件标记为 skipped，避免 Outbox 启动后重放老事件
    op.execute("UPDATE ontology_events SET dispatch_status = 'skipped'")
    op.create_index(
        "ix_ontology_events_pending_outbox",
        "ontology_events",
        ["tenant_id", "created_at"],
        unique=False,
        postgresql_where=sa.text("dispatch_status = 'pending'"),
    )

    # 5. agent_feedbacks 表
    op.create_table(
        "agent_feedbacks",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("trace_id", sa.String(length=64), nullable=False),
        sa.Column("thread_id", sa.String(length=128), nullable=True),
        sa.Column("score", sa.Integer(), nullable=False),
        sa.Column("category", sa.String(length=64), nullable=True),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_agent_feedbacks_tenant_created",
        "agent_feedbacks",
        ["tenant_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_agent_feedbacks_trace",
        "agent_feedbacks",
        ["tenant_id", "trace_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_agent_feedbacks_trace", table_name="agent_feedbacks")
    op.drop_index("ix_agent_feedbacks_tenant_created", table_name="agent_feedbacks")
    op.drop_table("agent_feedbacks")

    op.drop_index(
        "ix_ontology_events_pending_outbox",
        table_name="ontology_events",
        postgresql_where=sa.text("dispatch_status = 'pending'"),
    )
    op.drop_column("ontology_events", "dispatch_status")
    op.drop_column("ontology_events", "trigger_chain")
    op.drop_column("ontology_events", "trigger_depth")

    op.drop_column("workflow_triggers", "ignore_agent_events")

    op.drop_index("ix_knowledge_chunks_doc_ver_idx", table_name="knowledge_chunks")
    op.drop_constraint("uq_knowledge_chunks_doc_ver_idx", "knowledge_chunks", type_="unique")
    op.create_unique_constraint(
        "uq_knowledge_chunks_doc_idx",
        "knowledge_chunks",
        ["document_id", "chunk_index"],
    )
    op.drop_column("knowledge_chunks", "chunk_version")
    op.drop_column("knowledge_documents", "latest_version")
    op.drop_column("knowledge_documents", "active_version")

    op.drop_column("action_types", "target_object_type_codes")
