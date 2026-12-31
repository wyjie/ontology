"""
幂等初始化「星云研发管理中心 (rd_studio)」第二演示租户及研发管理全流程数据集：
- 租户 rd_studio + 研发管理员 rd_admin (Admin123!) + 质量负责人 qa_lead (Qa123456!)
- 6 个对象类型：
  1. product（产品）
  2. release（迭代版本，含状态机）
  3. requirement（需求，含状态机与向量化）
  4. review_record（评审记录）
  5. test_case（测试用例，含状态机与向量化）
  6. bug（缺陷，含状态机与根因向量化）
- 6 个关系类型：
  product_has_release / release_includes_req / req_has_review /
  req_has_test_case / req_has_bug / test_case_found_bug
- 2 个受控写回动作：
  1. batch_create_test_cases（batch_create_objects，需 QA 审批后批量入库并自动挂边至需求）
  2. submit_bug（create_object + create_link，提交缺陷并自动关联需求）
- 真实示例数据：1 产品、2 版本、2 需求、2 评审记录、3 条历史已归档高危 Bug、2 条基准用例及完整连线
- 2 份真实结构化知识库文档（默认由内置阅读顺序解析器切分并调用 Embedding 向量化，亦兼容外部解析服务）：
  1. 《星云支付引擎 V2.5 退款幂等与部分退款 PRD》（挂载至 REQ-2501 与 v2.5.0）
  2. 《V2.4 支付链路压测与故障复盘测试报告》（挂载至产品 星云支付引擎）
- 1 条已发布端到端编排流程 prd_to_test_cases：
  start -> knowledge_search（按需求 2 跳穿透 PRD 与压测报告）-> ontology_query（召回历史高危 Bug）
  -> llm（输出测试点与结构化用例）-> ontology_action（QA 审批批量入库）-> end

用法：
  cd service && .venv/bin/python scripts/seed_rd_demo.py
"""
import asyncio
import sys
import time
from pathlib import Path

SERVICE_ROOT = Path(__file__).resolve().parent.parent
if str(SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVICE_ROOT))

from sqlalchemy import select

from core.db import SessionLocal
from core.security import hash_password
from models.action import ActionType
from models.knowledge import KnowledgeDocument
from models.ontology import LinkType, ObjectType, OntologyLink
from models.tenant import Tenant
from models.user import User
from models.workflow import Workflow
from schemas.action import ActionTypeCreate, ActionTypeUpdate
from schemas.knowledge import MarkdownDocumentCreate
from schemas.ontology import LinkTypeCreate, ObjectTypeCreate
from schemas.ontology_link import LinkCreate, LinkUpdate
from schemas.ontology_object import ObjectUpsert
from schemas.workflow import WorkflowCreate, WorkflowPublishRequest
from services import (
    action_service,
    embedding_service,
    knowledge_service,
    ontology_link_service,
    ontology_object_service,
    ontology_schema_service,
    workflow_service,
)

# ---------------------------------------------------------------------------
# 两份真实研发知识库文档内容（含标题层级、表格、代码块、精确错误码与边界约束）
# ---------------------------------------------------------------------------

PRD_REFUND_V25_MD = """# 星云支付引擎 V2.5 退款幂等与部分退款 PRD

> 需求编号：REQ-2501 ｜ 目标版本：v2.5.0 ｜ 模块：退款核心引擎 ｜ 负责人：林致远

## 1. 背景与核心目标

星云支付引擎在 V2.4 线上运行期间曾暴露并发重复退款与多笔部分退款精度误差风险。V2.5 版本需重构退款受理接口 `POST /api/v2/payments/refund`，实现全链路强幂等、分布式资金锁与「分（整数）」精度核算。

核心验收指标：
- 单笔原订单支持最多 10 次累计部分退款，累计退款总额严禁超过原订单实付金额（含优惠券不退回原则）。
- 同一个 `idempotency_key` 在 72 小时幂等窗口内并发或重试请求，必须返回首次受理的退款单号 `refund_no`，严禁二次扣款。
- 退款核心链路 P99 响应时间 ≤ 120ms，渠道回调超时后 15 分钟内由定时对账补偿任务自动收敛终态。

## 2. 退款接口契约与幂等规则

### 2.1 请求参数与精度约束

1. 金额字段 `refund_amount_cents` 强制使用 **64 位整数（单位：分）**，严禁接收浮点小数（如 `19.99`），避免二进制浮点运算产生 0.01 元差额。
2. 请求头必须携带 `X-Idempotency-Key`（长度 16~64 位字母数字下划线），缺失或格式非法直接拒绝。
3. 当原订单处于 `paid` 或 `partially_refunded` 状态时允许退款；若订单已过 180 天可退有效期，返回业务拒绝。

```json
{
  "order_no": "ORD202611240001",
  "refund_amount_cents": 3500,
  "reason": "用户部分退货",
  "operator_id": "cs_008"
}
```

### 2.2 异常错误码与边界处理策略

| 错误码 | HTTP 状态 | 触发边界条件 | 预期处理策略 |
| --- | --- | --- | --- |
| `ERR_IDEMPOTENCY_CONFLICT` | 409 | 同一 `X-Idempotency-Key` 但请求体金额或订单号与首次不一致 | 拒绝执行并触发风控审计告警 |
| `ERR_DUP_409` | 200 | 同一 `X-Idempotency-Key` 且参数完全一致的重试/并发请求 | 幂等直接返回首次受理的 `refund_no` 与当前状态 |
| `ERR_REFUND_EXCEED_422` | 422 | 本次退款金额 + 已受理（含处理中）退款总额 > 原订单实付金额 | 事务回滚，返回当前剩余可退金额 `refundable_cents` |
| `ERR_REFUND_LIMIT_422` | 422 | 单笔订单累计部分退款次数超过上限 10 次 | 拒绝新建退款单，提示转人工客服通道 |
| `ERR_CHANNEL_TIMEOUT_504` | 202 | 银行/三方渠道同步受理超时（> 5s） | 退款单标记为 `processing`，严禁直接置 `failed`，交由对账补偿任务每 3 分钟轮询确认 |

## 3. 并发锁与状态机流转

- 受理前必须按 `order_no` 维度获取数据库行锁（`SELECT ... FOR UPDATE`）并校验 `refundable_cents >= refund_amount_cents`，同时扣减可退冻结额度。
- 状态机仅允许：`init -> processing -> succeeded / failed`，其中终态 `succeeded` 与 `failed` 不可逆转。
- 退款异步回调接口 `POST /api/v2/callbacks/channel-refund` 必须校验渠道 RSA 签名，重复回调同一终态需幂等返回 `SUCCESS`。
"""

TEST_REPORT_V24_MD = """# V2.4 支付链路压测与故障复盘测试报告

> 报告编号：QA-REP-2409 ｜ 关联产品：星云支付引擎 ｜ 编写人：周明月（QA Lead）

## 1. 压测概况与性能基线

本次针对 V2.4.0 支付与退款核心链路开展 500 并发持续 30 分钟压测，整体可用率 99.94%，但暴露出 3 类需在 V2.5 重点回归的高危缺陷模式。

| 压测场景 | 目标 QPS | 实测 P99 | 错误率 | 结论 |
| --- | --- | --- | --- | --- |
| 下单支付主链路 | 800 | 78ms | 0.00% | 通过 |
| 单订单正常全额退款 | 200 | 95ms | 0.01% | 通过 |
| 同订单 50 并发重复点击退款 | 150 | 410ms | 1.80% | 不通过（触发超退风险） |
| 弱网渠道回调延迟 8s 模拟 | 100 | 5120ms | 0.65% | 存在状态卡死 |

## 2. 高危故障复盘与必测回归清单

### 2.1 并发超退复盘（对应历史缺陷 BUG-2401）

在压测中模拟用户短时间双击退款按钮并叠加前端超时自动重试，旧版仅先 `SELECT` 余额再 `INSERT` 退款单，未对原订单加行级锁，导致两笔并发退款同时通过余额检查，合计退出了 200% 实付金额。
**V2.5 强制测试要求**：必须构造 20 线程并发使用不同 `X-Idempotency-Key` 对同一订单发起部分退款（总和超出余额），以及相同 `X-Idempotency-Key` 并发重试两类用例，验证零超退且资金台账守恒。

### 2.2 浮点精度误差复盘（对应历史缺陷 BUG-2402）

V2.4 使用 `float` 累加多次部分退款，在 `0.1 + 0.2 = 0.30000000000000004` 场景下导致最后一笔尾款 0.01 元无法退尽。
**V2.5 强制测试要求**：使用 100.01 元订单拆分为 3 笔及 10 笔（边界上限）不等额分位退款，并补充第 11 笔触发 `ERR_REFUND_LIMIT_422` 边界用例。

### 2.3 渠道超时状态卡死复盘（对应历史缺陷 BUG-2403）

渠道同步接口超过 5 秒断连时，旧代码直接返回失败并把退款单置 `failed`，但三方渠道实际已打款成功，引发资金单边账。
**V2.5 强制测试要求**：Mock 渠道 6s 超时返回 `ERR_CHANNEL_TIMEOUT_504`，确认退款单保留 `processing` 态并占用可退额度，随后模拟异步回调与对账补偿正确收敛至 `succeeded`。
"""


# ---------------------------------------------------------------------------
# 幂等辅助函数
# ---------------------------------------------------------------------------


async def _ensure_tenant(db) -> Tenant:
    tenant = await db.scalar(select(Tenant).where(Tenant.code == "rd_studio"))
    if tenant is None:
        tenant = Tenant(code="rd_studio", name="星云研发管理中心", status="active")
        db.add(tenant)
        await db.commit()
        await db.refresh(tenant)
        print(f"[+] 创建演示租户: {tenant.code} ({tenant.name})")
    else:
        print(f"[=] 租户已存在: {tenant.code} ({tenant.name})")
    return tenant


async def _ensure_user(
    db,
    tenant_id,
    *,
    username: str,
    password: str,
    nickname: str,
    email: str,
    role: str,
) -> User:
    user = await db.scalar(
        select(User).where(User.tenant_id == tenant_id, User.username == username)
    )
    if user is None:
        user = User(
            tenant_id=tenant_id,
            username=username,
            password_hash=hash_password(password),
            nickname=nickname,
            email=email,
            role=role,
            status="active",
        )
        db.add(user)
        await db.commit()
        await db.refresh(user)
        print(f"[+] 创建用户: {username} / {password} (role={role})")
    else:
        print(f"[=] 用户已存在: {username} (role={user.role})")
    return user


async def _ensure_object_type(db, tenant_id, payload: dict) -> ObjectType:
    existing = await db.scalar(
        select(ObjectType).where(
            ObjectType.tenant_id == tenant_id,
            ObjectType.code == payload["code"],
        )
    )
    if existing is not None:
        print(f"[=] ObjectType 已存在: {existing.code}")
        return existing
    created = await ontology_schema_service.create_object_type(
        db, tenant_id, ObjectTypeCreate(**payload)
    )
    print(f"[+] 创建 ObjectType: {created.code} ({created.name})")
    return created


async def _ensure_link_type(db, tenant_id, payload: dict) -> LinkType:
    existing = await db.scalar(
        select(LinkType).where(
            LinkType.tenant_id == tenant_id,
            LinkType.code == payload["code"],
        )
    )
    if existing is not None:
        print(f"[=] LinkType 已存在: {existing.code}")
        return existing
    created = await ontology_schema_service.create_link_type(
        db, tenant_id, LinkTypeCreate(**payload)
    )
    print(f"[+] 创建 LinkType: {created.code} ({created.name})")
    return created


async def _ensure_action_type(
    db, tenant_id, payload: dict, *, sync_update: bool = False
) -> ActionType:
    existing = await db.scalar(
        select(ActionType).where(
            ActionType.tenant_id == tenant_id,
            ActionType.code == payload["code"],
        )
    )
    if existing is not None:
        if sync_update:
            updated = await action_service.update_action_type(
                db,
                tenant_id,
                existing.id,
                ActionTypeUpdate(
                    name=payload["name"],
                    description=payload.get("description"),
                    input_schema=payload.get("input_schema"),
                    operations=payload.get("operations"),
                    require_approval=payload.get("require_approval"),
                ),
            )
            print(f"[~] 同步更新 ActionType: {updated.code} ({updated.name})")
            return updated
        print(f"[=] ActionType 已存在: {existing.code}")
        return existing
    created = await action_service.create_action_type(
        db, tenant_id, ActionTypeCreate(**payload)
    )
    print(f"[+] 创建 ActionType: {created.code} ({created.name})")
    return created


async def _ensure_object(db, tenant_id, actor_id: str, payload: dict):
    obj, created = await ontology_object_service.upsert_object(
        db,
        tenant_id,
        ObjectUpsert(**payload),
        actor_type="system",
        actor_id=actor_id,
    )
    flag = "+" if created else "="
    print(f"[{flag}] Object ({payload['object_type_code']}): {obj.title} ({payload['external_id']})")
    return obj


async def _ensure_link(
    db,
    tenant_id,
    actor_id: str,
    link_type: LinkType,
    source_id,
    target_id,
    properties: dict | None = None,
) -> None:
    existing = await db.scalar(
        select(OntologyLink).where(
            OntologyLink.tenant_id == tenant_id,
            OntologyLink.link_type_id == link_type.id,
            OntologyLink.source_object_id == source_id,
            OntologyLink.target_object_id == target_id,
        )
    )
    if existing is not None:
        if properties and (existing.properties or {}) != properties:
            await ontology_link_service.update_link(
                db,
                tenant_id,
                existing.id,
                LinkUpdate(properties=properties),
                actor_type="system",
                actor_id=actor_id,
            )
            print(f"[~] 更新 Link 属性 ({link_type.code}): {properties}")
        return
    await ontology_link_service.create_link(
        db,
        tenant_id,
        LinkCreate(
            link_type_code=link_type.code,
            source_object_id=source_id,
            target_object_id=target_id,
            properties=properties or {},
        ),
        actor_type="system",
        actor_id=actor_id,
    )
    print(f"[+] Link ({link_type.code}): {source_id} -> {target_id}")


async def _ensure_knowledge_doc(
    db,
    tenant_id,
    user_id,
    *,
    title: str,
    doc_type: str,
    content: str,
    tags: list[str],
    object_ids: list,
    relation: str,
) -> KnowledgeDocument:
    existing = await db.scalar(
        select(KnowledgeDocument).where(
            KnowledgeDocument.tenant_id == tenant_id,
            KnowledgeDocument.title == title,
        )
    )
    if existing is not None:
        if object_ids:
            await knowledge_service.bind_document_links(
                db, tenant_id, existing.id, object_ids, relation=relation
            )
        if existing.status != "ready":
            print(f"[~] 知识文档 '{title}' 当前状态为 {existing.status}，重新触发解析...")
            await knowledge_service.reparse_document(db, tenant_id, existing.id)
        else:
            print(f"[=] 知识文档已就绪: {title} ({existing.chunk_count} chunks)")
        return existing

    doc_out = await knowledge_service.create_markdown_document(
        db,
        tenant_id,
        user_id,
        MarkdownDocumentCreate(
            title=title,
            content=content,
            doc_type=doc_type,  # type: ignore[arg-type]
            tags=tags,
            object_ids=object_ids,
            relation=relation,  # type: ignore[arg-type]
            chunk_size=750,
            chunk_overlap=100,
        ),
    )
    print(f"[+] 创建并入队知识文档: {title} (status={doc_out.status}, job={doc_out.parse_job_id})")
    doc_orm = await db.scalar(
        select(KnowledgeDocument).where(KnowledgeDocument.id == doc_out.id)
    )
    return doc_orm  # type: ignore[return-value]


async def _wait_docs_ready(tenant_id, doc_ids: list, timeout_sec: float = 25.0) -> None:
    if not doc_ids:
        return
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        async with SessionLocal() as check_db:
            rows = list(
                await check_db.scalars(
                    select(KnowledgeDocument).where(
                        KnowledgeDocument.tenant_id == tenant_id,
                        KnowledgeDocument.id.in_(doc_ids),
                    )
                )
            )
        statuses = {d.title: (d.status, d.chunk_count, d.error_message) for d in rows}
        if all(st == "ready" for st, _, _ in statuses.values()):
            for title, (st, cnt, _) in statuses.items():
                print(f"[✓] 知识文档解析与向量化完成: {title} ({cnt} chunks)")
            return
        if any(st == "failed" for st, _, _ in statuses.values()):
            for title, (st, _, err) in statuses.items():
                if st == "failed":
                    print(f"[!] 知识文档 '{title}' 解析失败: {err}")
            return
        await asyncio.sleep(0.8)
    print("[!] 等待知识文档解析与向量化超时，请检查 EMBEDDING_API_KEY 配置（若启用外部解析服务请检查 DOC_PARSER_BASE_URL）")


# ---------------------------------------------------------------------------
# 主初始化流程
# ---------------------------------------------------------------------------


async def seed() -> None:
    print("=== 开始幂等初始化星云研发管理中心 (rd_studio) 演示数据 ===")
    seeded_doc_ids = []
    tenant_id = None

    async with SessionLocal() as db:
        tenant = await _ensure_tenant(db)
        tenant_id = tenant.id

        admin = await _ensure_user(
            db,
            tenant.id,
            username="rd_admin",
            password="Admin123!",
            nickname="林致远（研发负责人）",
            email="rd_admin@rd-studio.demo",
            role="admin",
        )
        await _ensure_user(
            db,
            tenant.id,
            username="qa_lead",
            password="Qa123456!",
            nickname="周明月（质量负责人）",
            email="qa_lead@rd-studio.demo",
            role="member",
        )
        actor_id = f"seed_rd:{admin.id}"

        # ------------------------------------------------------------------
        # 1. 创建 6 类研发管理 ObjectTypes
        # ------------------------------------------------------------------
        ot_product = await _ensure_object_type(
            db,
            tenant.id,
            {
                "code": "product",
                "name": "产品",
                "description": "企业核心软件产品线及业务领域归属",
                "title_field": "name",
                "properties_schema": [
                    {"name": "name", "label": "产品名称", "type": "string", "required": True},
                    {"name": "code", "label": "产品编码", "type": "string", "required": True},
                    {"name": "owner", "label": "产品负责人", "type": "string", "required": True},
                    {"name": "domain", "label": "业务领域", "type": "string"},
                    {"name": "description", "label": "产品简介", "type": "string"},
                ],
                "embedding_config": {
                    "enabled": True,
                    "fields": ["name", "domain", "description"],
                },
            },
        )

        ot_release = await _ensure_object_type(
            db,
            tenant.id,
            {
                "code": "release",
                "name": "迭代版本",
                "description": "产品的发版计划、生命周期状态与变更说明",
                "title_field": "version_name",
                "properties_schema": [
                    {"name": "version_name", "label": "版本号", "type": "string", "required": True},
                    {
                        "name": "status",
                        "label": "版本状态",
                        "type": "enum",
                        "required": True,
                        "enum_values": ["planning", "developing", "testing", "released"],
                        "default": "planning",
                    },
                    {"name": "target_date", "label": "计划发布日", "type": "date"},
                    {"name": "release_notes", "label": "版本目标与说明", "type": "string"},
                ],
                "state_config": {
                    "field": "status",
                    "initial": "planning",
                    "mode": "strict",
                    "transitions": {
                        "planning": ["developing"],
                        "developing": ["testing"],
                        "testing": ["released", "developing"],
                        "released": [],
                    },
                },
                "embedding_config": {
                    "enabled": True,
                    "fields": ["version_name", "release_notes"],
                },
            },
        )

        ot_requirement = await _ensure_object_type(
            db,
            tenant.id,
            {
                "code": "requirement",
                "name": "需求",
                "description": "业务与技术需求条目（可挂载结构化 PRD 知识文档）",
                "title_field": "title",
                "properties_schema": [
                    {"name": "title", "label": "需求标题", "type": "string", "required": True},
                    {"name": "req_code", "label": "需求编号", "type": "string", "required": True},
                    {
                        "name": "priority",
                        "label": "优先级",
                        "type": "enum",
                        "required": True,
                        "enum_values": ["P0", "P1", "P2"],
                        "default": "P1",
                    },
                    {
                        "name": "status",
                        "label": "需求状态",
                        "type": "enum",
                        "required": True,
                        "enum_values": ["draft", "reviewing", "approved", "developing", "testing", "done"],
                        "default": "draft",
                    },
                    {"name": "module", "label": "所属模块", "type": "string"},
                    {"name": "owner", "label": "需求负责人", "type": "string"},
                    {"name": "acceptance_summary", "label": "核心验收摘要", "type": "string"},
                ],
                "state_config": {
                    "field": "status",
                    "initial": "draft",
                    "mode": "warn",
                    "transitions": {
                        "draft": ["reviewing"],
                        "reviewing": ["approved", "draft"],
                        "approved": ["developing"],
                        "developing": ["testing"],
                        "testing": ["done", "developing"],
                        "done": [],
                    },
                },
                "embedding_config": {
                    "enabled": True,
                    "fields": ["title", "req_code", "module", "acceptance_summary"],
                },
            },
        )

        ot_review = await _ensure_object_type(
            db,
            tenant.id,
            {
                "code": "review_record",
                "name": "评审记录",
                "description": "PRD 需求评审、技术方案评审与测试方案评审纪要",
                "title_field": "title",
                "properties_schema": [
                    {"name": "title", "label": "评审主题", "type": "string", "required": True},
                    {
                        "name": "review_type",
                        "label": "评审类型",
                        "type": "enum",
                        "required": True,
                        "enum_values": ["prd_review", "tech_review", "test_review", "release_review"],
                        "default": "prd_review",
                    },
                    {
                        "name": "conclusion",
                        "label": "评审结论",
                        "type": "enum",
                        "required": True,
                        "enum_values": ["passed", "conditional", "rejected"],
                        "default": "passed",
                    },
                    {"name": "reviewer", "label": "主审人", "type": "string", "required": True},
                    {"name": "notes", "label": "评审结论与遗留项", "type": "string"},
                ],
                "embedding_config": {
                    "enabled": True,
                    "fields": ["title", "notes"],
                },
            },
        )

        ot_test_case = await _ensure_object_type(
            db,
            tenant.id,
            {
                "code": "test_case",
                "name": "测试用例",
                "description": "功能、边界、并发、安全与回归测试用例（支持 AI 审批后批量生成入库）",
                "title_field": "title",
                "properties_schema": [
                    {"name": "title", "label": "用例标题", "type": "string", "required": True},
                    {
                        "name": "priority",
                        "label": "优先级",
                        "type": "enum",
                        "required": True,
                        "enum_values": ["P0", "P1", "P2"],
                        "default": "P1",
                    },
                    {
                        "name": "case_type",
                        "label": "测试类型",
                        "type": "enum",
                        "required": True,
                        "enum_values": ["functional", "boundary", "concurrency", "security", "regression"],
                        "default": "functional",
                    },
                    {
                        "name": "status",
                        "label": "用例状态",
                        "type": "enum",
                        "required": True,
                        "enum_values": ["draft", "active", "deprecated"],
                        "default": "active",
                    },
                    {"name": "preconditions", "label": "前置条件", "type": "string"},
                    {"name": "steps", "label": "测试步骤", "type": "string", "required": True},
                    {"name": "expected_result", "label": "预期结果", "type": "string", "required": True},
                    {"name": "source_note", "label": "生成依据（PRD/历史缺陷）", "type": "string"},
                ],
                "state_config": {
                    "field": "status",
                    "initial": "active",
                    "mode": "warn",
                    "transitions": {
                        "draft": ["active"],
                        "active": ["deprecated"],
                        "deprecated": ["active"],
                    },
                },
                "embedding_config": {
                    "enabled": True,
                    "fields": ["title", "case_type", "steps", "expected_result", "source_note"],
                },
            },
        )

        ot_bug = await _ensure_object_type(
            db,
            tenant.id,
            {
                "code": "bug",
                "name": "缺陷",
                "description": "线上与测试缺陷单（已归档缺陷的根因经验用于驱动后续迭代测试点生成）",
                "title_field": "title",
                "properties_schema": [
                    {"name": "title", "label": "缺陷标题", "type": "string", "required": True},
                    {"name": "bug_code", "label": "缺陷编号", "type": "string"},
                    {
                        "name": "severity",
                        "label": "严重程度",
                        "type": "enum",
                        "required": True,
                        "enum_values": ["P0_blocker", "P1_critical", "P2_major", "P3_minor"],
                        "default": "P1_critical",
                    },
                    {
                        "name": "status",
                        "label": "缺陷状态",
                        "type": "enum",
                        "required": True,
                        "enum_values": ["open", "fixing", "verifying", "closed", "archived"],
                        "default": "open",
                    },
                    {"name": "module", "label": "所属模块", "type": "string"},
                    {"name": "repro_steps", "label": "复现步骤", "type": "string"},
                    {"name": "root_cause", "label": "根因分析与防回归经验", "type": "string"},
                ],
                "state_config": {
                    "field": "status",
                    "initial": "open",
                    "mode": "warn",
                    "transitions": {
                        "open": ["fixing"],
                        "fixing": ["verifying"],
                        "verifying": ["closed", "open"],
                        "closed": ["archived", "open"],
                        "archived": [],
                    },
                },
                "embedding_config": {
                    "enabled": True,
                    "fields": ["title", "module", "repro_steps", "root_cause"],
                },
            },
        )

        ot_developer = await _ensure_object_type(
            db,
            tenant.id,
            {
                "code": "developer",
                "name": "开发人员",
                "description": "研发工程师档案，通过多对多关系挂载至一个或多个产品并声明各自负责的模块与角色",
                "title_field": "name",
                "properties_schema": [
                    {"name": "name", "label": "姓名", "type": "string", "required": True},
                    {"name": "emp_no", "label": "工号", "type": "string", "required": True},
                    {
                        "name": "status",
                        "label": "在岗状态",
                        "type": "enum",
                        "required": True,
                        "enum_values": ["active", "busy", "on_leave"],
                        "default": "active",
                    },
                    {"name": "skills", "label": "擅长领域/技术栈", "type": "array"},
                    {"name": "email", "label": "企业邮箱", "type": "string"},
                ],
                "state_config": {
                    "field": "status",
                    "initial": "active",
                    "mode": "warn",
                    "transitions": {
                        "active": ["busy", "on_leave"],
                        "busy": ["active", "on_leave"],
                        "on_leave": ["active"],
                    },
                },
                "embedding_config": {
                    "enabled": True,
                    "fields": ["name", "skills", "email"],
                },
            },
        )

        # ------------------------------------------------------------------
        # 2. 创建 8 类 LinkTypes（含多对多带边属性的 product_has_developer）
        # ------------------------------------------------------------------
        lt_prod_rel = await _ensure_link_type(
            db,
            tenant.id,
            {
                "code": "product_has_release",
                "name": "包含版本",
                "reverse_name": "所属产品",
                "source_type_id": ot_product.id,
                "target_type_id": ot_release.id,
                "cardinality": "one_to_many",
            },
        )
        lt_rel_req = await _ensure_link_type(
            db,
            tenant.id,
            {
                "code": "release_includes_req",
                "name": "纳入需求",
                "reverse_name": "所属版本",
                "source_type_id": ot_release.id,
                "target_type_id": ot_requirement.id,
                "cardinality": "one_to_many",
            },
        )
        lt_req_rev = await _ensure_link_type(
            db,
            tenant.id,
            {
                "code": "req_has_review",
                "name": "包含评审",
                "reverse_name": "关联需求",
                "source_type_id": ot_requirement.id,
                "target_type_id": ot_review.id,
                "cardinality": "one_to_many",
            },
        )
        lt_req_tc = await _ensure_link_type(
            db,
            tenant.id,
            {
                "code": "req_has_test_case",
                "name": "覆盖用例",
                "reverse_name": "验证需求",
                "source_type_id": ot_requirement.id,
                "target_type_id": ot_test_case.id,
                "cardinality": "one_to_many",
            },
        )
        lt_req_bug = await _ensure_link_type(
            db,
            tenant.id,
            {
                "code": "req_has_bug",
                "name": "关联缺陷",
                "reverse_name": "来源需求",
                "source_type_id": ot_requirement.id,
                "target_type_id": ot_bug.id,
                "cardinality": "many_to_many",
            },
        )
        await _ensure_link_type(
            db,
            tenant.id,
            {
                "code": "test_case_found_bug",
                "name": "发现缺陷",
                "reverse_name": "由用例发现",
                "source_type_id": ot_test_case.id,
                "target_type_id": ot_bug.id,
                "cardinality": "many_to_many",
            },
        )
        lt_prod_dev = await _ensure_link_type(
            db,
            tenant.id,
            {
                "code": "product_has_developer",
                "name": "参研开发",
                "reverse_name": "参与产品",
                "description": "多对多关系：一个产品有多个开发，每个开发可参与多个产品并在边属性中声明负责模块与角色",
                "source_type_id": ot_product.id,
                "target_type_id": ot_developer.id,
                "cardinality": "many_to_many",
                "properties_schema": [
                    {
                        "name": "modules",
                        "label": "负责模块列表",
                        "type": "array",
                        "required": True,
                        "description": "该开发在此产品中负责的模块名称列表，如 ['退款核心引擎']",
                    },
                    {
                        "name": "role",
                        "label": "职责角色",
                        "type": "enum",
                        "required": True,
                        "enum_values": ["owner", "contributor"],
                        "default": "owner",
                        "description": "owner=模块主责开发，contributor=协开发/备岗",
                    },
                ],
            },
        )
        lt_dev_bug = await _ensure_link_type(
            db,
            tenant.id,
            {
                "code": "developer_assigned_bug",
                "name": "负责修复",
                "reverse_name": "指派开发",
                "description": "一对多关系：每条缺陷指派给一名主责开发人员修复",
                "source_type_id": ot_developer.id,
                "target_type_id": ot_bug.id,
                "cardinality": "one_to_many",
            },
        )

        # ------------------------------------------------------------------
        # 3. 创建 2 类 ActionTypes（声明 ref_object_type_code 驱动审批下拉选人）
        # ------------------------------------------------------------------
        await _ensure_action_type(
            db,
            tenant.id,
            {
                "code": "batch_create_test_cases",
                "name": "批量生成并挂接测试用例",
                "description": "根据 PRD 需求文档与历史高危缺陷生成多条测试用例，经 QA 人工审批确认后单事务批量创建 test_case 并自动挂接到目标 requirement",
                "input_schema": [
                    {
                        "name": "requirement_id",
                        "label": "目标需求",
                        "type": "string",
                        "required": True,
                        "ref_object_type_code": "requirement",
                        "description": "待挂接测试用例的 requirement 实例 UUID",
                    },
                    {
                        "name": "test_cases",
                        "label": "测试用例数组",
                        "type": "array",
                        "required": True,
                        "description": "每项需包含 title、priority(P0/P1/P2)、case_type(functional/boundary/concurrency/security/regression)、preconditions、steps、expected_result、source_note",
                    },
                ],
                "operations": [
                    {
                        "type": "batch_create_objects",
                        "object_type_code": "test_case",
                        "items_expr": "{{test_cases}}",
                        "default_properties": {"status": "active"},
                        "link_type_code": "req_has_test_case",
                        "link_direction": "in",
                        "parent_object_id_expr": "{{requirement_id}}",
                    }
                ],
                "require_approval": True,
            },
            sync_update=True,
        )

        await _ensure_action_type(
            db,
            tenant.id,
            {
                "code": "submit_bug",
                "name": "提报缺陷并指派开发",
                "description": "新建缺陷单（bug）、关联对应需求（requirement）并按项目/模块关系指派负责开发人员（developer）；审批时审批人可确认模型推荐或直接下拉改派其他开发",
                "input_schema": [
                    {
                        "name": "requirement_id",
                        "label": "关联需求",
                        "type": "string",
                        "required": True,
                        "ref_object_type_code": "requirement",
                        "description": "关联的 requirement 实例 UUID",
                    },
                    {
                        "name": "assignee_id",
                        "label": "指派开发人员",
                        "type": "string",
                        "required": True,
                        "ref_object_type_code": "developer",
                        "description": "请沿 requirement ← release ← product —[product_has_developer(modules)]→ developer 关系查出负责该模块的开发人员真实 UUID",
                    },
                    {
                        "name": "test_case_id",
                        "label": "来源测试用例（可选）",
                        "type": "string",
                        "required": False,
                        "ref_object_type_code": "test_case",
                        "description": "若由某条自动化或手工测试用例发现，传入对应 test_case 实例 UUID，将自动建立 test_case_found_bug 关系",
                    },
                    {"name": "title", "label": "缺陷标题", "type": "string", "required": True},
                    {
                        "name": "severity",
                        "label": "严重程度",
                        "type": "enum",
                        "required": True,
                        "enum_values": ["P0_blocker", "P1_critical", "P2_major", "P3_minor"],
                        "default": "P1_critical",
                    },
                    {"name": "module", "label": "所属模块", "type": "string", "required": True},
                    {"name": "repro_steps", "label": "复现步骤", "type": "string", "required": True},
                    {"name": "root_cause", "label": "初步根因/备注", "type": "string"},
                ],
                "operations": [
                    {
                        "type": "create_object",
                        "object_type_code": "bug",
                        "properties": {
                            "title": "{{title}}",
                            "severity": "{{severity}}",
                            "status": "open",
                            "module": "{{module}}",
                            "repro_steps": "{{repro_steps}}",
                            "root_cause": "{{root_cause}}",
                        },
                    },
                    {
                        "type": "create_link",
                        "link_type_code": "req_has_bug",
                        "source_id_expr": "{{requirement_id}}",
                        "target_id_expr": "{{step_0.object_id}}",
                    },
                    {
                        "type": "create_link",
                        "link_type_code": "developer_assigned_bug",
                        "source_id_expr": "{{assignee_id}}",
                        "target_id_expr": "{{step_0.object_id}}",
                    },
                    {
                        "type": "create_link",
                        "link_type_code": "test_case_found_bug",
                        "source_id_expr": "{{test_case_id}}",
                        "target_id_expr": "{{step_0.object_id}}",
                        "skip_if_empty": True,
                    },
                ],
                "require_approval": True,
            },
            sync_update=True,
        )

        # ------------------------------------------------------------------
        # 4. 灌入真实研发管理本体实例与关系网络
        # ------------------------------------------------------------------
        prod_pay = await _ensure_object(
            db,
            tenant.id,
            actor_id,
            {
                "object_type_code": "product",
                "external_id": "PROD_NEBULA_PAY",
                "properties": {
                    "name": "星云支付引擎",
                    "code": "NEBULA_PAY",
                    "owner": "林致远",
                    "domain": "金融交易与资金清结算",
                    "description": "承载全平台收单、退款、清分与渠道对账的高可用核心支付引擎",
                },
            },
        )
        prod_risk = await _ensure_object(
            db,
            tenant.id,
            actor_id,
            {
                "object_type_code": "product",
                "external_id": "PROD_NEBULA_RISK",
                "properties": {
                    "name": "星云风控中台",
                    "code": "NEBULA_RISK",
                    "owner": "苏晚晴",
                    "domain": "实时反欺诈与交易风控",
                    "description": "负责大额退款风控拦截、交易规则引擎与反洗钱实时监测",
                },
            },
        )

        # 3 名跨项目/分模块开发人员（展示多对多项目↔开发 + 边属性负责模块）
        dev_zhang = await _ensure_object(
            db,
            tenant.id,
            actor_id,
            {
                "object_type_code": "developer",
                "external_id": "DEV_ZHANGWEI",
                "properties": {
                    "name": "张伟",
                    "emp_no": "RD-1001",
                    "status": "active",
                    "skills": ["Go", "分布式事务", "退款幂等", "MySQL行锁"],
                    "email": "zhangwei@rd-studio.demo",
                },
            },
        )
        dev_chen = await _ensure_object(
            db,
            tenant.id,
            actor_id,
            {
                "object_type_code": "developer",
                "external_id": "DEV_CHENSIYUAN",
                "properties": {
                    "name": "陈思源",
                    "emp_no": "RD-1002",
                    "status": "active",
                    "skills": ["Java", "资金清结算", "T+1对账", "Flink"],
                    "email": "chensiyuan@rd-studio.demo",
                },
            },
        )
        dev_lin = await _ensure_object(
            db,
            tenant.id,
            actor_id,
            {
                "object_type_code": "developer",
                "external_id": "DEV_LINXIAOCHEN",
                "properties": {
                    "name": "林晓晨",
                    "emp_no": "RD-1003",
                    "status": "active",
                    "skills": ["Go", "Python", "银行渠道网关", "高并发回调", "反洗钱"],
                    "email": "linxiaochen@rd-studio.demo",
                },
            },
        )

        rel_v24 = await _ensure_object(
            db,
            tenant.id,
            actor_id,
            {
                "object_type_code": "release",
                "external_id": "REL_PAY_V240",
                "properties": {
                    "version_name": "v2.4.0",
                    "status": "released",
                    "target_date": "2026-10-18",
                    "release_notes": "支持多渠道收单路由与基础全额/部分退款能力",
                },
            },
        )
        rel_v25 = await _ensure_object(
            db,
            tenant.id,
            actor_id,
            {
                "object_type_code": "release",
                "external_id": "REL_PAY_V250",
                "properties": {
                    "version_name": "v2.5.0",
                    "status": "testing",
                    "target_date": "2026-12-05",
                    "release_notes": "核心退款引擎强幂等重构、整数分精度核算与异步回调超时自动对账补偿",
                },
            },
        )

        req_2501 = await _ensure_object(
            db,
            tenant.id,
            actor_id,
            {
                "object_type_code": "requirement",
                "external_id": "REQ_2501",
                "properties": {
                    "title": "退款幂等与部分退款核心引擎重构",
                    "req_code": "REQ-2501",
                    "priority": "P0",
                    "status": "testing",
                    "module": "退款核心引擎",
                    "owner": "林致远",
                    "acceptance_summary": "支持 72h X-Idempotency-Key 强幂等、最多 10 次分位整数部分退款、订单级行锁防并发超退及 5s 渠道超时 processing 对账补偿",
                },
            },
        )
        req_2502 = await _ensure_object(
            db,
            tenant.id,
            actor_id,
            {
                "object_type_code": "requirement",
                "external_id": "REQ_2502",
                "properties": {
                    "title": "商户对账单 T+1 自动导出与差异告警",
                    "req_code": "REQ-2502",
                    "priority": "P1",
                    "status": "developing",
                    "module": "资金对账中心",
                    "owner": "陈思源",
                    "acceptance_summary": "每日 02:30 自动拉取渠道账单并比对内部流水，单边账超 100 元自动触发企微/钉钉 P1 告警",
                },
            },
        )

        rev_prd = await _ensure_object(
            db,
            tenant.id,
            actor_id,
            {
                "object_type_code": "review_record",
                "external_id": "REV_2501_PRD",
                "properties": {
                    "title": "REQ-2501 退款重构 PRD 评审纪要",
                    "review_type": "prd_review",
                    "conclusion": "passed",
                    "reviewer": "周明月",
                    "notes": "通过；要求 QA 重点覆盖历史 V2.4 并发超退、0.01元精度丢失与渠道 5s 超时三类线上复盘故障。",
                },
            },
        )
        rev_tech = await _ensure_object(
            db,
            tenant.id,
            actor_id,
            {
                "object_type_code": "review_record",
                "external_id": "REV_2501_TECH",
                "properties": {
                    "title": "REQ-2501 分布式资金锁与幂等表技术方案评审",
                    "review_type": "tech_review",
                    "conclusion": "conditional",
                    "reviewer": "赵天宇（架构师）",
                    "notes": "有条件通过；要求在 refund_orders(order_no, idempotency_key) 建立唯一约束，并在参数不一致冲突时返回 ERR_IDEMPOTENCY_CONFLICT。",
                },
            },
        )

        # 3 条已归档历史高危 Bug（作为质量管理知识底座供语义召回）
        bug_2401 = await _ensure_object(
            db,
            tenant.id,
            actor_id,
            {
                "object_type_code": "bug",
                "external_id": "BUG_2401",
                "properties": {
                    "title": "并发重复点击退款导致同一订单超额退款 200%",
                    "bug_code": "BUG-2401",
                    "severity": "P0_blocker",
                    "status": "archived",
                    "module": "退款核心引擎",
                    "repro_steps": "对一笔 100 元已支付订单，使用 20 并发请求同时发起全额退款，2 笔以上同时返回成功。",
                    "root_cause": "旧版先查余额再插流水，缺少订单级 SELECT FOR UPDATE 行锁和 idempotency_key 唯一索引；后续所有涉及资金扣减的退款版本必须执行多线程并发防超退回归测试。",
                },
            },
        )
        bug_2402 = await _ensure_object(
            db,
            tenant.id,
            actor_id,
            {
                "object_type_code": "bug",
                "external_id": "BUG_2402",
                "properties": {
                    "title": "多次部分退款因浮点精度丢失导致最后 0.01 元无法退尽",
                    "bug_code": "BUG-2402",
                    "severity": "P1_critical",
                    "status": "archived",
                    "module": "退款核心引擎",
                    "repro_steps": "100.01 元订单分 3 次按浮点金额依次退款 33.33、33.34、33.34 元，第 3 笔报错可退余额不足。",
                    "root_cause": "后端使用 double 浮点数做累计退款减法出现 0.00000000000000004 误差；必须改为整型分（cents）并在测试中覆盖奇数分拆分及第 10/11 次部分退款上限。",
                },
            },
        )
        bug_2403 = await _ensure_object(
            db,
            tenant.id,
            actor_id,
            {
                "object_type_code": "bug",
                "external_id": "BUG_2403",
                "properties": {
                    "title": "银行渠道同步超时 5s 误置失败引发资金单边账",
                    "bug_code": "BUG-2403",
                    "severity": "P0_blocker",
                    "status": "archived",
                    "module": "退款核心引擎",
                    "repro_steps": "Mock 银行网关响应耗时 6 秒触发读取超时，系统将退款单直接标 failed，但银行实际打款成功。",
                    "root_cause": "超时属于未知中间态而非明确失败；必须保留 processing 状态且冻结可退额度，依赖异步回调验签或 T+1/定时对账补偿收敛终态，严禁超时释放余额供二次退款。",
                },
            },
        )

        # 2 条既有基准测试用例
        tc_base_1 = await _ensure_object(
            db,
            tenant.id,
            actor_id,
            {
                "object_type_code": "test_case",
                "external_id": "TC_2501_BASE_01",
                "properties": {
                    "title": "正常已支付订单全额退款主流程验证",
                    "priority": "P0",
                    "case_type": "functional",
                    "status": "active",
                    "preconditions": "存在已支付订单 ORD_001，实付金额 5000 分，180 天有效期内",
                    "steps": "携带合法 X-Idempotency-Key 调用 POST /api/v2/payments/refund 传入 refund_amount_cents=5000",
                    "expected_result": "返回 HTTP 200 与 refund_no，订单可退余额归 0，回调后状态收敛为 succeeded",
                    "source_note": "基准手工用例（对应 REQ-2501 第 2.1 节）",
                },
            },
        )
        tc_base_2 = await _ensure_object(
            db,
            tenant.id,
            actor_id,
            {
                "object_type_code": "test_case",
                "external_id": "TC_2501_BASE_02",
                "properties": {
                    "title": "缺失 X-Idempotency-Key 请求头参数校验拦截",
                    "priority": "P1",
                    "case_type": "boundary",
                    "status": "active",
                    "preconditions": "存在已支付订单 ORD_002",
                    "steps": "不传 X-Idempotency-Key 请求头或传入少于 16 位字符串调用退款接口",
                    "expected_result": "接口立即拒绝返回 400 参数非法，不生成退款记录且不冻结余额",
                    "source_note": "基准手工用例（对应 REQ-2501 第 2.1 节）",
                },
            },
        )

        # 串联全部本体图谱边
        await _ensure_link(db, tenant.id, actor_id, lt_prod_rel, prod_pay.id, rel_v24.id)
        await _ensure_link(db, tenant.id, actor_id, lt_prod_rel, prod_pay.id, rel_v25.id)
        await _ensure_link(db, tenant.id, actor_id, lt_rel_req, rel_v25.id, req_2501.id)
        await _ensure_link(db, tenant.id, actor_id, lt_rel_req, rel_v25.id, req_2502.id)
        await _ensure_link(db, tenant.id, actor_id, lt_req_rev, req_2501.id, rev_prd.id)
        await _ensure_link(db, tenant.id, actor_id, lt_req_rev, req_2501.id, rev_tech.id)
        await _ensure_link(db, tenant.id, actor_id, lt_req_tc, req_2501.id, tc_base_1.id)
        await _ensure_link(db, tenant.id, actor_id, lt_req_tc, req_2501.id, tc_base_2.id)
        await _ensure_link(db, tenant.id, actor_id, lt_req_bug, req_2501.id, bug_2401.id)
        await _ensure_link(db, tenant.id, actor_id, lt_req_bug, req_2501.id, bug_2402.id)
        await _ensure_link(db, tenant.id, actor_id, lt_req_bug, req_2501.id, bug_2403.id)

        # 多对多「产品 ↔ 开发人员」关系（边属性注明在各自项目中负责的模块与职责角色）
        await _ensure_link(
            db,
            tenant.id,
            actor_id,
            lt_prod_dev,
            prod_pay.id,
            dev_zhang.id,
            {"modules": ["退款核心引擎"], "role": "owner"},
        )
        await _ensure_link(
            db,
            tenant.id,
            actor_id,
            lt_prod_dev,
            prod_risk.id,
            dev_zhang.id,
            {"modules": ["交易风控规则"], "role": "contributor"},
        )
        await _ensure_link(
            db,
            tenant.id,
            actor_id,
            lt_prod_dev,
            prod_pay.id,
            dev_chen.id,
            {"modules": ["资金对账中心"], "role": "owner"},
        )
        await _ensure_link(
            db,
            tenant.id,
            actor_id,
            lt_prod_dev,
            prod_pay.id,
            dev_lin.id,
            {"modules": ["渠道网关与回调", "退款核心引擎"], "role": "contributor"},
        )
        await _ensure_link(
            db,
            tenant.id,
            actor_id,
            lt_prod_dev,
            prod_risk.id,
            dev_lin.id,
            {"modules": ["反洗钱监测"], "role": "owner"},
        )

        # 历史缺陷修复责任人关系
        await _ensure_link(db, tenant.id, actor_id, lt_dev_bug, dev_zhang.id, bug_2401.id)
        await _ensure_link(db, tenant.id, actor_id, lt_dev_bug, dev_zhang.id, bug_2402.id)
        await _ensure_link(db, tenant.id, actor_id, lt_dev_bug, dev_lin.id, bug_2403.id)

        # ------------------------------------------------------------------
        # 5. 上传并挂载 2 份真实知识库文档（自动切分并异步向量化）
        # ------------------------------------------------------------------
        doc_prd = await _ensure_knowledge_doc(
            db,
            tenant.id,
            admin.id,
            title="星云支付引擎 V2.5 退款幂等与部分退款 PRD",
            doc_type="prd",
            content=PRD_REFUND_V25_MD,
            tags=["V2.5", "退款", "幂等", "REQ-2501"],
            object_ids=[req_2501.id, rel_v25.id],
            relation="primary",
        )
        doc_report = await _ensure_knowledge_doc(
            db,
            tenant.id,
            admin.id,
            title="V2.4 支付链路压测与故障复盘测试报告",
            doc_type="test_report",
            content=TEST_REPORT_V24_MD,
            tags=["V2.4", "压测", "故障复盘", "回归基线"],
            object_ids=[prod_pay.id],
            relation="report",
        )
        seeded_doc_ids = [doc_prd.id, doc_report.id]

        # ------------------------------------------------------------------
        # 6. 创建并发布端到端质量管理流程 prd_to_test_cases
        # ------------------------------------------------------------------
        wf = await db.scalar(
            select(Workflow).where(
                Workflow.tenant_id == tenant.id,
                Workflow.code == "prd_to_test_cases",
            )
        )
        if wf is None:
            graph = {
                "nodes": [
                    {
                        "id": "start",
                        "type": "start",
                        "name": "选择待测需求",
                        "position": {"x": 60, "y": 190},
                        "config": {
                            "input_fields": [
                                {
                                    "name": "requirement_id",
                                    "label": "目标需求",
                                    "type": "object_picker",
                                    "object_type_code": "requirement",
                                    "required": True,
                                    "default": str(req_2501.id),
                                    "description": "选择需要生成测试点与用例的需求实例（自动沿图谱穿透关联 PRD 与产品复盘报告）",
                                },
                                {
                                    "name": "focus",
                                    "label": "测试关注重点",
                                    "type": "string",
                                    "required": True,
                                    "default": "退款幂等、并发防超退、分位精度与渠道超时补偿",
                                    "description": "用于混合召回 PRD 细则与历史已归档高危 Bug",
                                },
                            ]
                        },
                    },
                    {
                        "id": "kb_prd",
                        "type": "knowledge_search",
                        "name": "召回关联 PRD 与复盘报告",
                        "position": {"x": 310, "y": 190},
                        "config": {
                            "query_expr": "{{input.focus}}",
                            "object_ids_expr": "{{input.requirement_id}}",
                            "expand_depth": 2,
                            "expand_direction": "both",
                            "search_mode": "hybrid",
                            "rewrite_query": False,
                            "use_rerank": False,
                            "neighbor_window": 1,
                            "top_k": 6,
                            "output_key": "kb_docs",
                        },
                    },
                    {
                        "id": "query_bugs",
                        "type": "ontology_query",
                        "name": "召回历史已归档高危缺陷",
                        "position": {"x": 580, "y": 190},
                        "config": {
                            "query_expr": "{{input.focus}}",
                            "object_type_codes": ["bug"],
                            "states": ["archived", "closed"],
                            "top_k": 6,
                            "expand_depth": 0,
                            "output_key": "history_bugs",
                        },
                    },
                    {
                        "id": "gen_cases",
                        "type": "llm",
                        "name": "综合生成测试点与用例",
                        "position": {"x": 850, "y": 190},
                        "config": {
                            "system_prompt": (
                                "你是资深支付领域 QA 架构师。请严格结合【知识库 PRD/复盘报告原文】和【本体历史高危缺陷根因】，"
                                "为目标需求提炼高价值测试点并输出 4 条高质量结构化测试用例。"
                                "严格仅返回合法 JSON，不要包含 Markdown 代码块围栏，字段格式如下：\n"
                                "{\n"
                                '  "summary": "测试策略与风险综述（注明参考了哪些 PRD 章节与历史 Bug 编号）",\n'
                                '  "test_points": ["测试点1", "测试点2", "..."],\n'
                                '  "test_cases": [\n'
                                "    {\n"
                                '      "title": "清晰具体的用例标题",\n'
                                '      "priority": "P0 或 P1 或 P2",\n'
                                '      "case_type": "functional 或 boundary 或 concurrency 或 security 或 regression",\n'
                                '      "preconditions": "前置条件",\n'
                                '      "steps": "具体操作步骤",\n'
                                '      "expected_result": "明确可断言的预期结果（包含错误码/状态/资金守恒断言）",\n'
                                '      "source_note": "依据的 PRD 章节或历史缺陷编号"\n'
                                "    }\n"
                                "  ]\n"
                                "}"
                            ),
                            "user_prompt": (
                                "测试重点：{{input.focus}}\n\n"
                                "【知识库召回片段（PRD 与历史测试报告）】:\n{{vars.kb_docs.hits}}\n\n"
                                "【本体召回历史高危缺陷】:\n{{vars.history_bugs.hits}}"
                            ),
                            "output_format": "json",
                            "temperature": 0.1,
                            "output_key": "qa_plan",
                        },
                    },
                    {
                        "id": "save_cases",
                        "type": "ontology_action",
                        "name": "QA 审批并批量入库用例",
                        "position": {"x": 1120, "y": 190},
                        "config": {
                            "action_code": "batch_create_test_cases",
                            "require_approval": True,
                            "params": {
                                "requirement_id": "{{input.requirement_id}}",
                                "test_cases": "{{vars.qa_plan.test_cases}}",
                            },
                            "output_key": "batch_result",
                        },
                    },
                    {
                        "id": "end",
                        "type": "end",
                        "name": "输出验收结果",
                        "position": {"x": 1390, "y": 190},
                        "config": {
                            "output_mapping": {
                                "summary": "{{vars.qa_plan.summary}}",
                                "test_points": "{{vars.qa_plan.test_points}}",
                                "created_result": "{{vars.batch_result}}",
                            }
                        },
                    },
                ],
                "edges": [
                    {"source": "start", "target": "kb_prd"},
                    {"source": "kb_prd", "target": "query_bugs"},
                    {"source": "query_bugs", "target": "gen_cases"},
                    {"source": "gen_cases", "target": "save_cases"},
                    {"source": "save_cases", "target": "end"},
                ],
            }
            wf = await workflow_service.create_workflow(
                db,
                tenant.id,
                admin.id,
                WorkflowCreate(
                    code="prd_to_test_cases",
                    name="PRD + 历史缺陷生成测试点与用例审批流",
                    description="自动沿需求图谱召回挂载的 PRD 与历史压测报告，融合已归档高危 Bug 根因生成结构化测试用例，经 QA 人工审批后单事务批量落库并挂接需求",
                    draft_graph=graph,  # type: ignore[arg-type]
                ),
            )
            await workflow_service.publish_workflow(
                db,
                tenant.id,
                wf.id,
                admin.id,
                WorkflowPublishRequest(changelog="初始化研发质量管理闭环 v1"),
            )
            print(f"[+] 创建并发布流程: {wf.code} ({wf.name})")
        else:
            print(f"[=] 流程已存在: {wf.code} ({wf.name})")

        # ------------------------------------------------------------------
        # 6.2 创建并发布「自动化测试失败归因与缺陷指派审批流」test_failure_to_bug
        # ------------------------------------------------------------------
        wf_bug = await db.scalar(
            select(Workflow).where(
                Workflow.tenant_id == tenant.id,
                Workflow.code == "test_failure_to_bug",
            )
        )
        if wf_bug is None:
            bug_graph = {
                "nodes": [
                    {
                        "id": "start",
                        "type": "start",
                        "name": "接收测试失败证据",
                        "position": {"x": 60, "y": 190},
                        "config": {
                            "input_fields": [
                                {
                                    "name": "test_case_id",
                                    "label": "失败测试用例",
                                    "type": "object_picker",
                                    "object_type_code": "test_case",
                                    "required": True,
                                    "default": str(tc_base_1.id),
                                    "description": "自动化测试执行失败的 test_case 实例 UUID",
                                },
                                {
                                    "name": "test_case_title",
                                    "label": "用例标题",
                                    "type": "string",
                                    "required": False,
                                    "default": "",
                                    "description": "失败用例名称摘要",
                                },
                                {
                                    "name": "target_url",
                                    "label": "被测地址",
                                    "type": "string",
                                    "required": False,
                                    "default": "",
                                    "description": "Playwright 执行测试的目标站点 URL",
                                },
                                {
                                    "name": "failure_summary",
                                    "label": "失败原因摘要",
                                    "type": "string",
                                    "required": True,
                                    "default": "",
                                    "description": "预期结果与实际结果的差异说明",
                                },
                                {
                                    "name": "repro_steps",
                                    "label": "自动化复现步骤",
                                    "type": "string",
                                    "required": True,
                                    "default": "",
                                    "description": "Playwright 执行步骤与测试输入",
                                },
                                {
                                    "name": "error_log",
                                    "label": "错误日志与截图信息",
                                    "type": "string",
                                    "required": False,
                                    "default": "",
                                    "description": "断言报错、HTTP 响应或控制台异常详情",
                                },
                            ]
                        },
                    },
                    {
                        "id": "triage_agent",
                        "type": "agent",
                        "name": "图谱定责与历史排障",
                        "position": {"x": 330, "y": 190},
                        "config": {
                            "allow_actions": False,
                            "max_steps": 8,
                            "system_prompt": (
                                "你是研发质量归因专家。你的职责是沿本体图谱准确查出失败测试用例的归属需求、所属模块与负责开发人员，"
                                "并检索相关历史缺陷做根因参考（严禁调用任何写回 Action）。\n"
                                "必须执行以下步骤：\n"
                                "1. 调用 query_subgraph（以 test_case_id 为起点，depth=3，direction='both'）或 get_object_detail，"
                                "完整追溯 test_case ←[req_has_test_case]— requirement ←[release_includes_req]— release ←[product_has_release]— product —[product_has_developer]→ developer。\n"
                                "2. 重点查看 product_has_developer 关系边上的 properties（modules 与 role），找出负责该需求 module 的主责开发（优先 role='owner'，同时列出 contributor 作为备选）。\n"
                                "3. 调用 search_ontology 检索相似的历史 bug（object_type_codes=['bug']），判断是否属于历史故障回归。\n"
                                "4. 在最终输出中必须逐项写明：requirement_id 真实 UUID、所属 module、推荐 assignee_id 真实 UUID、开发人员姓名与工号、推荐理由（含边属性证据）、建议严重程度（P0_blocker/P1_critical/P2_major/P3_minor）与初步根因分析。"
                            ),
                            "prompt": (
                                "自动化测试执行失败，请基于本体图谱完成需求追溯、开发人员定责与初步根因分析：\n"
                                "- 失败测试用例 ID: {{input.test_case_id}}\n"
                                "- 用例标题: {{input.test_case_title}}\n"
                                "- 被测地址: {{input.target_url}}\n"
                                "- 失败摘要: {{input.failure_summary}}\n"
                                "- 复现步骤:\n{{input.repro_steps}}\n"
                                "- 执行错误日志与证据:\n{{input.error_log}}"
                            ),
                            "output_key": "triage_report",
                        },
                    },
                    {
                        "id": "extract_bug_payload",
                        "type": "llm",
                        "name": "缺陷定级与参数结构化",
                        "position": {"x": 620, "y": 190},
                        "config": {
                            "system_prompt": (
                                "你是缺陷单结构化转换器。请严格根据上游【图谱定责报告】与【测试失败原始证据】提取缺陷提报参数，"
                                "严格仅返回合法 JSON（禁止包含 Markdown 代码块围栏），所有 UUID 必须原样来自上游报告，严禁编造：\n"
                                "{\n"
                                '  "requirement_id": "真实 requirement UUID",\n'
                                '  "assignee_id": "推荐主责 developer 真实 UUID",\n'
                                '  "title": "简明准确的缺陷标题（不超过 80 字）",\n'
                                '  "severity": "P0_blocker 或 P1_critical 或 P2_major 或 P3_minor",\n'
                                '  "module": "所属模块名",\n'
                                '  "repro_steps": "清晰编号的复现步骤（含被测地址、输入数据、实际结果 vs 预期结果）",\n'
                                '  "root_cause": "初步根因、历史回归对比与指派该开发的图谱依据",\n'
                                '  "triage_summary": "一句话说明归属需求、推荐指派人与风险等级"\n'
                                "}"
                            ),
                            "user_prompt": (
                                "【图谱定责与历史排障报告】:\n{{vars.triage_report}}\n\n"
                                "【测试失败原始证据】:\n"
                                "test_case_id: {{input.test_case_id}}\n"
                                "test_case_title: {{input.test_case_title}}\n"
                                "target_url: {{input.target_url}}\n"
                                "failure_summary: {{input.failure_summary}}\n"
                                "repro_steps: {{input.repro_steps}}\n"
                                "error_log: {{input.error_log}}"
                            ),
                            "output_format": "json",
                            "temperature": 0.1,
                            "output_key": "bug_draft",
                        },
                    },
                    {
                        "id": "submit_bug_action",
                        "type": "ontology_action",
                        "name": "人工审批并提报指派缺陷",
                        "position": {"x": 910, "y": 190},
                        "config": {
                            "action_code": "submit_bug",
                            "require_approval": True,
                            "params": {
                                "requirement_id": "{{vars.bug_draft.requirement_id}}",
                                "assignee_id": "{{vars.bug_draft.assignee_id}}",
                                "test_case_id": "{{input.test_case_id}}",
                                "title": "{{vars.bug_draft.title}}",
                                "severity": "{{vars.bug_draft.severity}}",
                                "module": "{{vars.bug_draft.module}}",
                                "repro_steps": "{{vars.bug_draft.repro_steps}}",
                                "root_cause": "{{vars.bug_draft.root_cause}}",
                            },
                            "output_key": "submit_result",
                        },
                    },
                    {
                        "id": "end",
                        "type": "end",
                        "name": "输出缺陷单与归因报告",
                        "position": {"x": 1190, "y": 190},
                        "config": {
                            "output_mapping": {
                                "triage_summary": "{{vars.bug_draft.triage_summary}}",
                                "bug_draft": "{{vars.bug_draft}}",
                                "submit_result": "{{vars.submit_result}}",
                            }
                        },
                    },
                ],
                "edges": [
                    {"source": "start", "target": "triage_agent"},
                    {"source": "triage_agent", "target": "extract_bug_payload"},
                    {"source": "extract_bug_payload", "target": "submit_bug_action"},
                    {"source": "submit_bug_action", "target": "end"},
                ],
            }
            wf_bug = await workflow_service.create_workflow(
                db,
                tenant.id,
                admin.id,
                WorkflowCreate(
                    code="test_failure_to_bug",
                    name="自动化测试失败归因与缺陷指派审批流",
                    description="接收自动化测试失败用例与 Playwright 证据，沿本体图谱追溯需求、产品及模块主责开发，定级后经人工审批（支持下拉改派开发）创建缺陷并建立需求/用例/开发溯源关系",
                    draft_graph=bug_graph,  # type: ignore[arg-type]
                ),
            )
            await workflow_service.publish_workflow(
                db,
                tenant.id,
                wf_bug.id,
                admin.id,
                WorkflowPublishRequest(changelog="初始化自动化测试失败自动提缺陷与指派闭环 v1"),
            )
            print(f"[+] 创建并发布流程: {wf_bug.code} ({wf_bug.name})")
        else:
            print(f"[=] 流程已存在: {wf_bug.code} ({wf_bug.name})")

        # ------------------------------------------------------------------
        # 7. 同步本体实例向量（确保历史 Bug / 需求 / 用例均可语义召回）
        # ------------------------------------------------------------------
        try:
            stats = await embedding_service.sync_tenant_embeddings(
                db, tenant.id, limit=50
            )
            print(f"[+] 实体向量化同步完成: {stats}")
        except Exception as exc:
            print(f"[!] 实体向量化同步跳过（不影响演示数据写入）: {exc}")

    # 等待知识文档解析与知识块向量化完成
    if tenant_id is not None:
        await _wait_docs_ready(tenant_id, seeded_doc_ids)

    print("\n=== 星云研发管理中心 (rd_studio) 初始化完成 ===")
    print("  租户编码: rd_studio")
    print("  研发管理员: rd_admin / Admin123!")
    print("  质量负责人: qa_lead / Qa123456!")


if __name__ == "__main__":
    asyncio.run(seed())
