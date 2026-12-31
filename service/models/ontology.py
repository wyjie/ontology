"""
本体核心数据模型（M1）

两层建模架构：
- 元模型层（Schema 定义）：ObjectType（对象类型）、LinkType（关系类型）
- 实例数据层（图谱数据）：OntologyObject（对象实例/节点）、OntologyLink（关系实例/边）
- 审计事件层：OntologyEvent（不可变变更日志，同时作为下游触发器事件源）
"""
import uuid
from datetime import datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from core.config import settings
from core.db import Base
from models.base import TenantMixin, TimestampMixin, UUIDPkMixin


class ObjectType(UUIDPkMixin, TenantMixin, TimestampMixin, Base):
    """
    对象类型定义表（元模型 / 实体蓝图）
    用来定义每个租户有哪些“实体种类”以及它们的属性规则、状态机和向量化策略。
    例如房产演示租户在这里配置 employee(员工)、house(房产)、community(小区)、district(片区)。
    把它类比成数据库里的“建表语句 / 设计图纸”（只不过图纸本身存成了一条数据，按 tenant_id 隔离）：
    ObjectType 存的是“有什么种类的实体”（比如房产演示租户在这里插 4 条记录：employee、house、community、district）；
    OntologyObject（objects 表）存的才是“具体哪一个人/哪套房”（比如员工张三、阳光花园 3-201）。
    各字段作用（以配置“员工 employee”为例）：
    code：程序和 API 用的唯一标识，如 "employee"。
    name：给人看的展示名，如 "员工"。
    description：业务解释，也会喂给 DeepSeek/Agent 让它理解这个实体代表什么。
    title_field：指定拿 properties 里哪个字段当实例标题。比如配 "full_name"，创建员工实例时系统就自动把 properties["full_name"]（如“张三”）提取填到 objects.title。
    properties_schema：定义这个实体有哪些属性及校验规则（如姓名必填字符串、手机号字符串、状态枚举 ["signing", "active", "resigned"]）。以后写入 objects 时后端拿它做强校验。
    state_config：定义状态机（如初始状态 signing，允许 signing -> active -> resigned，以及模式是 strict 强拦截还是 warn 告警放行）。像“片区”“小区”没有生命周期，这个字段就填 NULL。
    embedding_config：控制要不要向量化、拼哪些字段做向量。比如 house 配 {"enabled": true, "fields": ["title", "highlights", "address"]}。
    status：active（启用）或 archived（归档停用，不删历史数据）。
    """
    __tablename__ = "object_types"
    __table_args__ = (
        UniqueConstraint("tenant_id", "code", name="uq_object_types_tenant_code"),
    )

    code: Mapped[str] = mapped_column(
        String(64),
        comment="对象类型唯一编码（租户内唯一，程序/API/Hook 引用标识，如 employee、house）",
    )
    name: Mapped[str] = mapped_column(
        String(128),
        comment="对象类型中文/展示名称（如：员工、房产）",
    )
    description: Mapped[str | None] = mapped_column(
        Text,
        comment="业务含义描述（同时提供给 LLM/Agent 理解该实体的语义）",
    )
    title_field: Mapped[str | None] = mapped_column(
        String(64),
        comment="指定用 properties 中的哪个字段作为实例展示标题（如 name/title）；为空时回退到 external_id 或 id",
    )
    properties_schema: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB,
        default=list,
        server_default=text("'[]'::jsonb"),
        comment="属性结构定义列表（字段名、标签、类型、是否必填、枚举值、默认值等），用于实例写入时强校验",
    )
    state_config: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB,
        comment="生命周期状态机配置（状态字段名、初始值、strict/warn模式、允许的流转边）；不启用状态机时为 NULL",
    )
    embedding_config: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB,
        comment="向量化配置（是否开启 enabled、参与拼接语义文本的字段列表 fields、模板等）；不向量化时为 NULL",
    )
    status: Mapped[str] = mapped_column(
        String(16),
        default="active",
        comment="元模型状态：active（启用）/ archived（归档停用）",
    )


class LinkType(UUIDPkMixin, TenantMixin, TimestampMixin, Base):
    """
    关系类型定义表（元模型 / 连线规则）
    用来定义哪两种 ObjectType 之间允许建立什么关系、方向含义、基数约束及关系属性。
    例如：employee --[manages / 负责房产]--> house，house --[belongs_to / 属于小区]--> community。
    objects 表里的 external_id 和 embedding 分别什么时候用？
    external_id（外部业务系统主键）：
    含义：这个实体在企业原有业务系统里的 ID，比如 HR 系统的工号 "EMP_10086"、房源 ERP 的编号 "HOUSE_8899"。
    什么时候用：
    Hook 幂等更新（最核心）：HR 第一次推“张三签合同（EMP_10086）”，本体里不存在 → 新建；三天后 HR 再推“张三已入职（EMP_10086）”，后端拿 (tenant_id, object_type_id, "EMP_10086") 查到已有记录 → 更新，而不会建出两个张三。
    自动建关系：房源系统推来新房源时，报文里通常带的是 community_code="COMM_001"（而不是本体的 UUID），Webhook 触发器就靠 external_id="COMM_001" 找到对应小区实体并自动连线。
    如果管理员在后台手工新建一个实体、没有外部来源，这个字段就留 NULL（这就是为什么唯一索引加了 WHERE external_id IS NOT NULL）。
    embedding（语义向量）：
    什么时候写入：当 ObjectType.embedding_config.enabled == true 且实体创建或关键文本字段变化时，后台异步把对应字段拼成 embedding_text，调用 text-embedding-v4 算出 1024 维浮点数数组写进 embedding（不阻塞外部 Hook 请求）。
    什么时候查询：当用户或 LangGraph Agent 用自然语言模糊搜实体时（例如“海淀靠近地铁、南北通透的改善三居”），先把问题也向量化，用 pgvector 和 objects.embedding 算余弦相似度召回最相关的实体，再结合 properties 条件过滤和 links 跳查。
    """
    __tablename__ = "link_types"
    __table_args__ = (
        UniqueConstraint("tenant_id", "code", name="uq_link_types_tenant_code"),
    )

    code: Mapped[str] = mapped_column(
        String(64),
        comment="关系类型唯一编码（租户内唯一，如 employee_manages_house）",
    )
    name: Mapped[str] = mapped_column(
        String(128),
        comment="正向关系名称（从起点指向终点，如：负责房产、属于小区）",
    )
    reverse_name: Mapped[str | None] = mapped_column(
        String(128),
        comment="反向关系名称（从终点回看起点，如：负责经纪人、包含房产）",
    )
    description: Mapped[str | None] = mapped_column(
        Text,
        comment="关系业务含义描述（同时提供给 LLM/Agent 理解关系语义）",
    )
    source_type_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("object_types.id", ondelete="RESTRICT"),
        index=True,
        comment="起点对象类型 ID（关联 object_types.id）",
    )
    target_type_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("object_types.id", ondelete="RESTRICT"),
        index=True,
        comment="终点对象类型 ID（关联 object_types.id）",
    )
    cardinality: Mapped[str] = mapped_column(
        String(16),
        default="many_to_many",
        comment="关系基数约束：one_to_one（一对一）/ one_to_many（一对多）/ many_to_many（多对多）",
    )
    properties_schema: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB,
        default=list,
        server_default=text("'[]'::jsonb"),
        comment="关系边自身的属性结构定义（如分配时间 assigned_at、角色占比等）",
    )
    status: Mapped[str] = mapped_column(
        String(16),
        default="active",
        comment="关系类型状态：active（启用）/ archived（归档停用）",
    )


class OntologyObject(UUIDPkMixin, TenantMixin, TimestampMixin, Base):
    """
    对象实例表（图谱中的节点）
    存储每个租户下具体的业务实体最新快照，例如“员工张三”、“阳光花园 3-201 房源”。
    """
    __tablename__ = "objects"
    __table_args__ = (
        # 局部唯一索引：仅当 external_id 非空时保证 (租户 + 类型 + 外部主键) 唯一，支撑 Hook 幂等 Upsert
        Index(
            "uq_objects_tenant_type_external_id",
            "tenant_id",
            "object_type_id",
            "external_id",
            unique=True,
            postgresql_where=text("external_id IS NOT NULL"),
        ),
        # 按租户 + 实体类型 + 状态高频筛选索引
        Index("ix_objects_tenant_type_state", "tenant_id", "object_type_id", "state"),
        # JSONB GIN 索引：加速对 properties 内字段的等值/包含查询（@>）
        Index("ix_objects_properties_gin", "properties", postgresql_using="gin"),
        # pgvector HNSW 余弦相似度向量索引：加速语义近似检索
        Index(
            "ix_objects_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )

    object_type_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("object_types.id", ondelete="RESTRICT"),
        index=True,
        comment="所属对象类型 ID（关联 object_types.id）",
    )
    external_id: Mapped[str | None] = mapped_column(
        String(128),
        comment="外部业务系统主键（如 HR 工号 EMP_1001、房源编号 HOUSE_889），用于 Webhook 幂等同步与跨系统关联，手工创建时可空",
    )
    title: Mapped[str] = mapped_column(
        String(255),
        default="",
        comment="冗余存储的实例展示名（按 ObjectType.title_field 自动提取），便于列表与图谱直接展示",
    )
    state: Mapped[str | None] = mapped_column(
        String(64),
        comment="冗余存储的当前生命周期状态值（如 signing/active/resigned），便于索引过滤；未启用状态机时为 NULL",
    )
    properties: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        default=dict,
        server_default=text("'{}'::jsonb"),
        comment="实例具体属性值（JSONB），写入时按 ObjectType.properties_schema 严格校验",
    )
    embedding_text: Mapped[str | None] = mapped_column(
        Text,
        comment="拼接后用于生成向量的语义文本摘要（便于排查召回效果和判断是否需要重算向量）",
    )
    embedding: Mapped[list[float] | None] = mapped_column(
        Vector(settings.embedding_dim),
        comment="实例语义向量（由 text-embedding-v4 异步生成），用于自然语言相似度检索",
    )
    embedding_status: Mapped[str] = mapped_column(
        String(16),
        default="none",
        comment="向量生成状态：none（未启用）/ pending（待生成）/ ready（已就绪）/ failed（生成失败）",
    )
    version: Mapped[int] = mapped_column(
        Integer,
        default=1,
        comment="乐观锁版本号，每次更新自增，用于防止并发修改覆盖",
    )


class OntologyLink(UUIDPkMixin, TenantMixin, TimestampMixin, Base):
    """
    关系实例表（图谱中的有向边）
    存储两个具体对象实例之间的关联关系，例如“员工张三 --[负责房产]--> 房源889”。
    在数据库里，一条边是有方向的，比如定义关系为：员工(source) --[负责房产]--> 房产(target)：
    正向索引 (tenant_id, source_object_id, link_type_id)：查出边——已知“员工张三（source）”，问“他负责哪些房产？”时走这个索引。
    反向索引 (tenant_id, target_object_id, link_type_id)：查入边——已知“房源 889（target）”，问“这套房是谁负责的？”时走这个索引
    因为数据库复合索引遵循最左前缀原则：只有 (tenant_id, source_object_id, ...) 时，按 target_object_id 查会退化成全表扫描。
    而在本体图谱和 N 跳查询里，双向查邻居（从员工找房、从房找小区、从小区反查所有房和经纪人）一样高频，所以必须正向 + 反向成对建索引。
    """
    __tablename__ = "links"
    __table_args__ = (
        # 同一租户下，相同起点、终点与关系类型只允许存在一条边，防止重复建边
        UniqueConstraint(
            "tenant_id",
            "link_type_id",
            "source_object_id",
            "target_object_id",
            name="uq_links_tenant_type_src_tgt",
        ),
        # 正向图遍历索引：已知起点查所有出边（如：查员工张三负责哪些房产）
        Index("ix_links_tenant_src_type", "tenant_id", "source_object_id", "link_type_id"),
        # 反向图遍历索引：已知终点查所有入边（如：查房源889由哪位员工负责）
        Index("ix_links_tenant_tgt_type", "tenant_id", "target_object_id", "link_type_id"),
    )

    link_type_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("link_types.id", ondelete="RESTRICT"),
        index=True,
        comment="所属关系类型 ID（关联 link_types.id）",
    )
    source_object_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("objects.id", ondelete="CASCADE"),
        comment="关系起点对象实例 ID（关联 objects.id）",
    )
    target_object_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("objects.id", ondelete="CASCADE"),
        comment="关系终点对象实例 ID（关联 objects.id）",
    )
    properties: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        default=dict,
        server_default=text("'{}'::jsonb"),
        comment="关系边自身的属性值（JSONB），写入时按 LinkType.properties_schema 校验",
    )


class OntologyEvent(UUIDPkMixin, TenantMixin, Base):
    """
    本体领域事件与审计日志表（只追加、不修改）
    记录每一次实体/状态/关系的变更前后快照与 diff，既用于审计回溯，也作为下游触发器与 LangGraph 事件驱动的数据源。
    注意：object_type_id / object_id / link_id 故意不加外键，确保删除实体或关系后历史审计记录依然完整保留。
    """
    __tablename__ = "ontology_events"
    __table_args__ = (
        # 按时间倒序查询租户最新事件流
        Index("ix_ontology_events_tenant_created", "tenant_id", "created_at"),
        # 按单个实体回溯其完整变更历史
        Index("ix_ontology_events_tenant_object", "tenant_id", "object_id", "created_at"),
        # 按事件类型筛选（如查询所有 object.state_changed 事件）
        Index("ix_ontology_events_tenant_type", "tenant_id", "event_type", "created_at"),
        # Outbox 待派发局部索引（仅索引 pending 行，极小且高效）
        Index(
            "ix_ontology_events_pending_outbox",
            "tenant_id",
            "created_at",
            postgresql_where=text("dispatch_status = 'pending'"),
        ),
    )

    event_type: Mapped[str] = mapped_column(
        String(64),
        comment="事件类型：object.created / object.updated / object.state_changed / object.deleted / link.created / link.deleted / action.executed",
    )
    object_type_id: Mapped[uuid.UUID | None] = mapped_column(
        comment="关联的对象类型 ID（无外键约束，防删元模型受阻或丢审计）",
    )
    object_id: Mapped[uuid.UUID | None] = mapped_column(
        comment="关联的对象实例 ID（无外键约束，实体删除后仍可追溯历史）",
    )
    link_id: Mapped[uuid.UUID | None] = mapped_column(
        comment="关联的关系实例 ID（无外键约束）",
    )
    actor_type: Mapped[str] = mapped_column(
        String(16),
        comment="触发操作的主体类型：user（管理员/成员）/ api_key（外部接口）/ webhook（触发器）/ agent（LangGraph 流程）",
    )
    actor_id: Mapped[str | None] = mapped_column(
        String(128),
        comment="触发操作的主体标识（如 user_id、api_key_id、webhook_code、workflow_run_id）",
    )
    before_data: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB,
        comment="变更前的对象/关系快照（创建类事件为 NULL）",
    )
    after_data: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB,
        comment="变更后的对象/关系快照（删除类事件为 NULL）",
    )
    diff: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB,
        comment="变更差异明细（例如变动属性列表、from_state -> to_state）",
    )
    trigger_depth: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default=text("0"),
        comment="事件触发接力深度（用户直调为 0，每触发一层 Workflow 自增 1，防无限死循环）",
    )
    trigger_chain: Mapped[list[str]] = mapped_column(
        JSONB,
        default=list,
        server_default=text("'[]'::jsonb"),
        comment="事件已走过的触发器签名链（如 trigger_id:object_id），用于成环截断",
    )
    dispatch_status: Mapped[str] = mapped_column(
        String(16),
        default="pending",
        server_default=text("'pending'"),
        comment="Outbox 派发状态：pending / dispatched / skipped / failed",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        comment="事件发生时间（带时区）",
    )
