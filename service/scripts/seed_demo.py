"""
幂等初始化「星河房产」演示租户及完整本体数据集：
- 租户 realty_demo + 管理员 demo_admin (Admin123!) + 经纪人 broker_li (Broker123!)
- 4 个对象类型：district（片区）/ community（小区）/ house（房产，含状态机）/ employee（经纪人）
- 3 个关系类型：district_has_community / community_has_house / employee_manages_house
- 2 个动作类型：adjust_house_price（调价，需人工审批）/ reassign_house_agent（换绑主责经纪人，自动执行）
- 2 个片区、3 个小区、6 套房源、3 名经纪人及完整连线
- 1 个已发布示例编排流程：house_price_review（含人工审批与本体动作节点）
- 自动触发一次真实向量化同步（无有效密钥/断网时优雅跳过）

用法：
  cd service && .venv/bin/python scripts/seed_demo.py
"""
import asyncio
import sys
from pathlib import Path

# 确保直接执行 `python scripts/seed_demo.py` 时可导入 service/ 下的模块
SERVICE_ROOT = Path(__file__).resolve().parent.parent
if str(SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVICE_ROOT))

from sqlalchemy import select

from core.db import SessionLocal
from core.security import hash_password
from models.action import ActionType
from models.integration import WebhookTrigger
from models.ontology import LinkType, ObjectType, OntologyLink
from models.tenant import Tenant
from models.user import User
from models.workflow import Workflow, WorkflowTrigger
from schemas.action import ActionTypeCreate
from schemas.ontology import LinkTypeCreate, ObjectTypeCreate
from schemas.ontology_link import LinkCreate
from schemas.ontology_object import ObjectUpsert
from schemas.webhook import WebhookTriggerCreate
from schemas.workflow import WorkflowCreate, WorkflowPublishRequest, WorkflowTriggerCreate
from services import (
    action_service,
    embedding_service,
    ontology_link_service,
    ontology_object_service,
    ontology_schema_service,
    webhook_service,
    workflow_service,
)


async def _ensure_tenant(db) -> Tenant:
    tenant = await db.scalar(select(Tenant).where(Tenant.code == "realty_demo"))
    if tenant is None:
        tenant = Tenant(code="realty_demo", name="星河房产演示租户", status="active")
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


async def _ensure_object_type(
    db, tenant_id, payload: dict, *, merge_optional_props: bool = False
) -> ObjectType:
    existing = await db.scalar(
        select(ObjectType).where(
            ObjectType.tenant_id == tenant_id,
            ObjectType.code == payload["code"],
        )
    )
    if existing is not None:
        if merge_optional_props:
            existing_names = {p["name"] for p in (existing.properties_schema or [])}
            added = [
                p
                for p in payload.get("properties_schema", [])
                if p["name"] not in existing_names and not p.get("required")
            ]
            if added:
                existing.properties_schema = [*(existing.properties_schema or []), *added]
                if not existing.embedding_config or not existing.embedding_config.get("enabled"):
                    all_names = {p["name"] for p in existing.properties_schema}
                    emb_fields = [
                        f for f in (payload.get("embedding_config") or {}).get("fields", [])
                        if f in all_names
                    ]
                    if emb_fields:
                        existing.embedding_config = {"enabled": True, "fields": emb_fields}
                await db.commit()
                await db.refresh(existing)
                print(f"[~] 为已有 ObjectType '{existing.code}' 补充可选属性: {[p['name'] for p in added]}")
            else:
                print(f"[=] ObjectType 已存在: {existing.code}")
        else:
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


async def _ensure_action_type(db, tenant_id, payload: dict) -> ActionType:
    existing = await db.scalar(
        select(ActionType).where(
            ActionType.tenant_id == tenant_id,
            ActionType.code == payload["code"],
        )
    )
    if existing is not None:
        print(f"[=] ActionType 已存在: {existing.code}")
        return existing
    created = await action_service.create_action_type(
        db, tenant_id, ActionTypeCreate(**payload)
    )
    print(f"[+] 创建 ActionType: {created.code} ({created.name})")
    return created


async def _ensure_link(
    db,
    tenant_id,
    link_type: LinkType,
    source_id,
    target_id,
    actor_id: str,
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


async def seed() -> None:
    async with SessionLocal() as db:
        tenant = await _ensure_tenant(db)
        admin = await _ensure_user(
            db,
            tenant.id,
            username="demo_admin",
            password="Admin123!",
            nickname="王店长（望京大区）",
            email="demo_admin@realty-demo.local",
            role="admin",
        )
        await _ensure_user(
            db,
            tenant.id,
            username="broker_li",
            password="Broker123!",
            nickname="李明（高级经纪人）",
            email="liming@realty-demo.local",
            role="member",
        )

        # ------------------------------------------------------------------
        # 1. 元模型：4 个 ObjectType
        # ------------------------------------------------------------------
        ot_district = await _ensure_object_type(
            db,
            tenant.id,
            {
                "code": "district",
                "name": "片区",
                "description": "城市核心商圈与行政片区",
                "title_field": "name",
                "properties_schema": [
                    {"name": "name", "label": "片区名称", "type": "string", "required": True},
                    {"name": "city", "label": "所属城市", "type": "string", "required": True},
                    {
                        "name": "tier",
                        "label": "商圈等级",
                        "type": "enum",
                        "required": True,
                        "enum_values": ["core", "sub_center", "emerging"],
                        "default": "core",
                    },
                    {"name": "description", "label": "片区特点", "type": "string"},
                ],
                "embedding_config": {
                    "enabled": True,
                    "fields": ["name", "city", "description"],
                },
            },
        )

        ot_community = await _ensure_object_type(
            db,
            tenant.id,
            {
                "code": "community",
                "name": "小区",
                "description": "住宅小区基础档案与周边配套",
                "title_field": "name",
                "properties_schema": [
                    {"name": "name", "label": "小区名称", "type": "string", "required": True},
                    {"name": "address", "label": "详细地址", "type": "string"},
                    {"name": "built_year", "label": "建成年份", "type": "int"},
                    {"name": "avg_price", "label": "参考均价(万/平)", "type": "float"},
                    {"name": "subway_info", "label": "地铁交通", "type": "string"},
                    {"name": "tags", "label": "特色标签", "type": "array"},
                    {"name": "description", "label": "小区简介", "type": "string"},
                ],
                "embedding_config": {
                    "enabled": True,
                    "fields": ["name", "address", "subway_info", "description"],
                },
            },
        )

        ot_house = await _ensure_object_type(
            db,
            tenant.id,
            {
                "code": "house",
                "name": "房产",
                "description": "在售/在管二手房源信息与挂牌价格",
                "title_field": "title",
                "properties_schema": [
                    {"name": "title", "label": "房源标题", "type": "string", "required": True},
                    {
                        "name": "status",
                        "label": "房源状态",
                        "type": "enum",
                        "required": True,
                        "enum_values": ["draft", "listed", "reserved", "sold", "off_shelf"],
                        "default": "listed",
                        "description": "房源生命周期状态",
                    },
                    {
                        "name": "total_price",
                        "label": "挂牌总价(万元)",
                        "type": "float",
                        "required": True,
                        "description": "单位：万元，如 195 表示 195 万元",
                    },
                    {
                        "name": "rooms",
                        "label": "居室数",
                        "type": "int",
                        "required": True,
                        "description": "几居室，如 2=两居室，3=三居室",
                    },
                    {"name": "area_sqm", "label": "建筑面积(㎡)", "type": "float", "required": True},
                    {
                        "name": "orientation",
                        "label": "朝向",
                        "type": "enum",
                        "enum_values": ["南北通透", "纯南", "东南", "西南", "东西"],
                    },
                    {"name": "floor_info", "label": "楼层信息", "type": "string"},
                    {"name": "highlights", "label": "核心卖点", "type": "string"},
                    {"name": "price_note", "label": "调价备注", "type": "string"},
                ],
                "state_config": {
                    "field": "status",
                    "initial": "listed",
                    "mode": "strict",
                    "transitions": {
                        "draft": ["listed"],
                        "listed": ["reserved", "off_shelf"],
                        "reserved": ["listed", "sold"],
                        "off_shelf": ["listed"],
                        "sold": [],
                    },
                },
                "embedding_config": {
                    "enabled": True,
                    "fields": ["title", "orientation", "floor_info", "highlights"],
                },
            },
        )

        ot_employee = await _ensure_object_type(
            db,
            tenant.id,
            {
                "code": "employee",
                "name": "经纪人",
                "description": "门店维护房源与带看的经纪人团队",
                "title_field": "full_name",
                "properties_schema": [
                    {"name": "full_name", "label": "姓名", "type": "string", "required": True},
                    {
                        "name": "status",
                        "label": "在职状态",
                        "type": "enum",
                        "required": True,
                        "enum_values": ["signing", "active", "resigned"],
                        "default": "active",
                    },
                    {"name": "role_title", "label": "岗位职级", "type": "string"},
                    {"name": "phone", "label": "联系电话", "type": "string"},
                    {"name": "store_name", "label": "所属门店", "type": "string"},
                    {"name": "specialty", "label": "擅长领域", "type": "string"},
                ],
                "state_config": {
                    "field": "status",
                    "initial": "active",
                    "mode": "strict",
                    "transitions": {
                        "signing": ["active", "resigned"],
                        "active": ["resigned"],
                        "resigned": [],
                    },
                },
                "embedding_config": {
                    "enabled": True,
                    "fields": ["full_name", "role_title", "store_name", "specialty"],
                },
            },
            merge_optional_props=True,
        )

        # ------------------------------------------------------------------
        # 2. 元模型：3 个 LinkType
        # ------------------------------------------------------------------
        lt_dist_comm = await _ensure_link_type(
            db,
            tenant.id,
            {
                "code": "district_has_community",
                "name": "下辖小区",
                "reverse_name": "所属片区",
                "description": "片区与住宅小区的归属关系",
                "source_type_id": ot_district.id,
                "target_type_id": ot_community.id,
                "cardinality": "one_to_many",
            },
        )

        lt_comm_house = await _ensure_link_type(
            db,
            tenant.id,
            {
                "code": "community_has_house",
                "name": "包含房源",
                "reverse_name": "所属小区",
                "description": "小区与在售房源的归属关系",
                "source_type_id": ot_community.id,
                "target_type_id": ot_house.id,
                "cardinality": "one_to_many",
            },
        )

        lt_emp_house = await _ensure_link_type(
            db,
            tenant.id,
            {
                "code": "employee_manages_house",
                "name": "主责维护",
                "reverse_name": "主责经纪人",
                "description": "房源当前主责维护经纪人（每套房源唯一主责人）",
                "source_type_id": ot_employee.id,
                "target_type_id": ot_house.id,
                "cardinality": "one_to_many",
                "properties_schema": [
                    {"name": "assigned_role", "label": "维护角色", "type": "string", "default": "主维护人"},
                ],
            },
        )

        # ------------------------------------------------------------------
        # 3. ActionType：调价（需店长审批） & 换绑主责经纪人（自动执行）
        # ------------------------------------------------------------------
        await _ensure_action_type(
            db,
            tenant.id,
            {
                "code": "adjust_house_price",
                "name": "房源挂牌调价",
                "description": "修改指定房源的挂牌总价（万元）并记录调价原因，涉及关键报价变动必须经店长审批确认",
                "require_approval": True,
                "input_schema": [
                    {
                        "name": "house_id",
                        "label": "房源对象 ID",
                        "type": "string",
                        "required": True,
                        "description": "目标房源的 UUID",
                    },
                    {
                        "name": "new_price",
                        "label": "新挂牌总价(万元)",
                        "type": "float",
                        "required": True,
                        "description": "调整后的挂牌总价（单位：万元）",
                    },
                    {
                        "name": "reason",
                        "label": "调价原因",
                        "type": "string",
                        "required": True,
                        "description": "业主调价理由或市场说明",
                    },
                ],
                "operations": [
                    {
                        "type": "update_object",
                        "object_id_expr": "{{house_id}}",
                        "properties": {
                            "total_price": "{{new_price}}",
                            "price_note": "{{reason}}",
                        },
                    }
                ],
            },
        )

        await _ensure_action_type(
            db,
            tenant.id,
            {
                "code": "reassign_house_agent",
                "name": "改派房源主责经纪人",
                "description": "将房源的主责维护经纪人替换为新的在职经纪人",
                "require_approval": False,
                "input_schema": [
                    {"name": "house_id", "label": "房源对象 ID", "type": "string", "required": True},
                    {"name": "employee_id", "label": "新经纪人 ID", "type": "string", "required": True},
                ],
                "operations": [
                    {
                        "type": "replace_link",
                        "link_type_code": "employee_manages_house",
                        "direction": "in",
                        "object_id_expr": "{{house_id}}",
                        "peer_id_expr": "{{employee_id}}",
                        "properties": {"assigned_role": "主维护人"},
                    }
                ],
            },
        )

        # ------------------------------------------------------------------
        # 4. 示例实例（按 external_id 幂等 Upsert）
        # ------------------------------------------------------------------
        actor = f"seed:{admin.id}"

        async def upsert(code: str, ext_id: str, props: dict):
            obj, _ = await ontology_object_service.upsert_object(
                db,
                tenant.id,
                ObjectUpsert(object_type_code=code, external_id=ext_id, properties=props),
                actor_type="system",
                actor_id=actor,
            )
            return obj

        # 片区
        d_wangjing = await upsert(
            "district",
            "DIST_WANGJING",
            {
                "name": "望京片区",
                "city": "北京",
                "tier": "core",
                "description": "互联网科技总部聚集，14/15号线双地铁，配套成熟宜居",
            },
        )
        d_shangdi = await upsert(
            "district",
            "DIST_SHANGDI",
            {
                "name": "上地片区",
                "city": "北京",
                "tier": "core",
                "description": "海淀软件园核心居住圈，通勤便捷，优质教育配套集中",
            },
        )

        # 小区
        c_xingfu = await upsert(
            "community",
            "COMM_XINGFU",
            {
                "name": "幸福花园",
                "address": "朝阳区望京广顺北大街18号",
                "built_year": 2012,
                "avg_price": 2.15,
                "subway_info": "步行400米直达14号线东湖渠站",
                "tags": ["近地铁", "人车分流", "刚需首选", "高绿化"],
                "description": "望京高性价比成熟社区，主力刚需两三居，绿化率38%，物业响应快",
            },
        )
        c_rongke = await upsert(
            "community",
            "COMM_RONGKE",
            {
                "name": "融科橄榄城",
                "address": "朝阳区望京阜通东大街12号",
                "built_year": 2010,
                "avg_price": 3.4,
                "subway_info": "步行600米到15号线望京东站",
                "tags": ["品质社区", "大园林", "改善优选"],
                "description": "望京标杆品质社区，欧式中央园林景观，适合家庭改善置业",
            },
        )
        c_wanxiang = await upsert(
            "community",
            "COMM_WANXIANG",
            {
                "name": "万橡府",
                "address": "海淀区上地信息路8号",
                "built_year": 2019,
                "avg_price": 3.8,
                "subway_info": "临近13号线上地站",
                "tags": ["次新房", "科技住宅", "学区配套"],
                "description": "海淀次新改善大盘，精装交付，软件园程序员家庭置业热门小区",
            },
        )

        # 经纪人
        e_liming = await upsert(
            "employee",
            "EMP_LIMING",
            {
                "full_name": "李明",
                "status": "active",
                "role_title": "资深商圈经理",
                "phone": "138-0013-8001",
                "store_name": "望京幸福花园旗舰店",
                "specialty": "深耕幸福花园及望京刚需三居室，成交周期短，熟悉贷款政策",
            },
        )
        e_chenjing = await upsert(
            "employee",
            "EMP_CHENJING",
            {
                "full_name": "陈静",
                "status": "active",
                "role_title": "改善豪宅顾问",
                "phone": "138-0013-8002",
                "store_name": "望京东中心店",
                "specialty": "专注融科橄榄城大户型与置换全流程服务",
            },
        )
        e_zhoukai = await upsert(
            "employee",
            "EMP_ZHOUKAI",
            {
                "full_name": "周凯",
                "status": "active",
                "role_title": "海淀置业顾问",
                "phone": "138-0013-8003",
                "store_name": "上地软件园店",
                "specialty": "熟悉上地及海淀次新盘、学区与公积金组合贷",
            },
        )

        # 房源
        h_xf_501 = await upsert(
            "house",
            "HOUSE_XF_3_2_501",
            {
                "title": "幸福花园 3号楼2单元501（南北通透三居）",
                "status": "listed",
                "total_price": 195.0,
                "rooms": 3,
                "area_sqm": 98.5,
                "orientation": "南北通透",
                "floor_info": "中楼层 / 共18层",
                "highlights": "满五唯一免个税，地铁口步行5分钟，明厨明卫，业主诚心急售价格可谈",
                "price_note": "初始挂牌价 195 万",
            },
        )
        h_xf_802 = await upsert(
            "house",
            "HOUSE_XF_5_1_802",
            {
                "title": "幸福花园 5号楼1单元802（精装刚需三居）",
                "status": "listed",
                "total_price": 182.0,
                "rooms": 3,
                "area_sqm": 92.0,
                "orientation": "纯南",
                "floor_info": "中楼层 / 共16层",
                "highlights": "全南向采光极佳，2023年全新北欧风精装修，拎包入住，紧邻社区花园",
                "price_note": "近期直降 8 万，性价比突出",
            },
        )
        h_xf_1203 = await upsert(
            "house",
            "HOUSE_XF_1_3_1203",
            {
                "title": "幸福花园 1号楼3单元1203（高层观景两居）",
                "status": "listed",
                "total_price": 148.0,
                "rooms": 2,
                "area_sqm": 74.0,
                "orientation": "东南",
                "floor_info": "高楼层 / 共20层",
                "highlights": "视野无遮挡，低总价上车望京核心，适合年轻情侣与单身刚需",
                "price_note": "标准市场挂牌价",
            },
        )
        h_xf_1601 = await upsert(
            "house",
            "HOUSE_XF_6_1_1601",
            {
                "title": "幸福花园 6号楼1单元1601（大户型改善三居）",
                "status": "listed",
                "total_price": 238.0,
                "rooms": 3,
                "area_sqm": 116.0,
                "orientation": "南北通透",
                "floor_info": "高楼层 / 共18层",
                "highlights": "小区稀缺双卫三居，带独立储藏间与地下固定车位，视野开阔",
                "price_note": "含车位报价",
            },
        )
        h_rk_901 = await upsert(
            "house",
            "HOUSE_RK_2_1_901",
            {
                "title": "融科橄榄城 2号楼1单元901（园林景观三居）",
                "status": "listed",
                "total_price": 365.0,
                "rooms": 3,
                "area_sqm": 135.0,
                "orientation": "南北通透",
                "floor_info": "中楼层 / 共22层",
                "highlights": "正看中央欧式园林，大面宽客厅，人车分流静谧舒适，品质改善首选",
                "price_note": "业主置换诚意出售",
            },
        )
        h_wx_602 = await upsert(
            "house",
            "HOUSE_WX_8_2_602",
            {
                "title": "万橡府 8号楼2单元602（次新精装四居）",
                "status": "reserved",
                "total_price": 488.0,
                "rooms": 4,
                "area_sqm": 152.0,
                "orientation": "南北通透",
                "floor_info": "低楼层 / 共15层",
                "highlights": "全屋新风恒温系统，步行可达软件园，已收定金待网签",
                "price_note": "客户已付定金锁定",
            },
        )

        # ------------------------------------------------------------------
        # 5. 建立全套图谱连线
        # ------------------------------------------------------------------
        await _ensure_link(db, tenant.id, lt_dist_comm, d_wangjing.id, c_xingfu.id, actor)
        await _ensure_link(db, tenant.id, lt_dist_comm, d_wangjing.id, c_rongke.id, actor)
        await _ensure_link(db, tenant.id, lt_dist_comm, d_shangdi.id, c_wanxiang.id, actor)

        for h in (h_xf_501, h_xf_802, h_xf_1203, h_xf_1601):
            await _ensure_link(db, tenant.id, lt_comm_house, c_xingfu.id, h.id, actor)
            await _ensure_link(
                db, tenant.id, lt_emp_house, e_liming.id, h.id, actor, {"assigned_role": "主维护人"}
            )

        await _ensure_link(db, tenant.id, lt_comm_house, c_rongke.id, h_rk_901.id, actor)
        await _ensure_link(
            db, tenant.id, lt_emp_house, e_chenjing.id, h_rk_901.id, actor, {"assigned_role": "主维护人"}
        )

        await _ensure_link(db, tenant.id, lt_comm_house, c_wanxiang.id, h_wx_602.id, actor)
        await _ensure_link(
            db, tenant.id, lt_emp_house, e_zhoukai.id, h_wx_602.id, actor, {"assigned_role": "主维护人"}
        )
        print("[+] 演示实体与图谱连线同步完成（14 个对象实例 + 15 条关系边）")

        # ------------------------------------------------------------------
        # 6. 示例 Workflow（含人工审批与 Action 节点）并发布 v1
        # ------------------------------------------------------------------
        existing_wf = await db.scalar(
            select(Workflow).where(
                Workflow.tenant_id == tenant.id,
                Workflow.code == "house_price_review",
            )
        )
        if existing_wf is None:
            wf = await workflow_service.create_workflow(
                db,
                tenant.id,
                admin.id,
                WorkflowCreate(
                    code="house_price_review",
                    name="房源调价智能复核流",
                    description="先用大模型评估调价合理性，再挂起等待店长人工审批，批准后自动执行 adjust_house_price 写回本体",
                    draft_graph={
                        "nodes": [
                            {"id": "start", "type": "start", "name": "接收调价申请", "position": {"x": 80, "y": 160}, "config": {}},
                            {
                                "id": "review_llm",
                                "type": "llm",
                                "name": "AI 市场合理性评估",
                                "position": {"x": 320, "y": 160},
                                "config": {
                                    "system_prompt": "你是资深房产价格评估专家，请简短给出调价合理性评估与建议（100字内）。",
                                    "user_prompt": "房源ID: {{input.house_id}}，申请调整为 {{input.new_price}} 万元，原因：{{input.reason}}",
                                    "output_key": "ai_review",
                                },
                            },
                            {
                                "id": "apply_price",
                                "type": "ontology_action",
                                "name": "执行挂牌调价（店长审批）",
                                "position": {"x": 600, "y": 160},
                                "config": {
                                    "action_code": "adjust_house_price",
                                    "require_approval": True,
                                    "params": {
                                        "house_id": "{{input.house_id}}",
                                        "new_price": "{{input.new_price}}",
                                        "reason": "{{input.reason}}",
                                    },
                                    "output_key": "action_result",
                                },
                            },
                            {"id": "end", "type": "end", "name": "流程结束", "position": {"x": 880, "y": 160}, "config": {}},
                        ],
                        "edges": [
                            {"source": "start", "target": "review_llm"},
                            {"source": "review_llm", "target": "apply_price"},
                            {"source": "apply_price", "target": "end"},
                        ],
                    },
                ),
            )
            await workflow_service.publish_workflow(
                db,
                tenant.id,
                wf.id,
                admin.id,
                WorkflowPublishRequest(changelog="初始化演示版本 v1"),
            )
            print(f"[+] 创建并发布示例 Workflow: {wf.code} (v1)")
            target_wf = wf
        else:
            print(f"[=] 示例 Workflow 已存在: {existing_wf.code}")
            target_wf = existing_wf

        # ------------------------------------------------------------------
        # 6.1 示例 WorkflowTrigger（监听房源状态流转，默认关闭防误触发，可在画布开启）
        # ------------------------------------------------------------------
        existing_wf_trigger = await db.scalar(
            select(WorkflowTrigger).where(
                WorkflowTrigger.tenant_id == tenant.id,
                WorkflowTrigger.workflow_id == target_wf.id,
                WorkflowTrigger.name == "房源状态变更自动复核",
            )
        )
        if existing_wf_trigger is None:
            await workflow_service.create_trigger(
                db,
                tenant.id,
                target_wf.id,
                WorkflowTriggerCreate(
                    name="房源状态变更自动复核",
                    event_type="object.state_changed",
                    object_type_code="house",
                    filter_condition={"to_state": "listed"},
                    input_mapping={
                        "house_id": "{{object_id}}",
                        "new_price": "{{after_data.properties.total_price}}",
                        "reason": "房源重新挂牌自动触发复核",
                    },
                    enabled=False,
                ),
            )
            print("[+] 创建示例 WorkflowTrigger: 房源状态变更自动复核 (enabled=False)")
        else:
            print("[=] 示例 WorkflowTrigger 已存在")

        # ------------------------------------------------------------------
        # 6.2 示例入站 WebhookTrigger（ERP 房源同步 + 状态字典 + 自动建边）
        # ------------------------------------------------------------------
        existing_wh = await db.scalar(
            select(WebhookTrigger).where(
                WebhookTrigger.tenant_id == tenant.id,
                WebhookTrigger.code == "erp_house_sync",
            )
        )
        if existing_wh is None:
            await webhook_service.create_trigger(
                db,
                tenant.id,
                WebhookTriggerCreate(
                    code="erp_house_sync",
                    name="ERP 房源增量同步钩子",
                    description="接收门店 ERP 房源变更推送，自动翻译中文状态并关联所属小区与主责经纪人",
                    target_object_type_code="house",
                    external_id_path="erp_house_code",
                    field_mappings=[
                        {"source": "house_title", "target": "title", "required": True},
                        {
                            "source": "sale_status",
                            "target": "status",
                            "value_map": {
                                "草稿": "draft",
                                "在售": "listed",
                                "已定": "reserved",
                                "已成交": "sold",
                                "下架": "off_shelf",
                            },
                            "default": "listed",
                        },
                        {"source": "price_wan", "target": "total_price", "required": True},
                        {"source": "room_count", "target": "rooms", "required": True},
                        {"source": "area", "target": "area_sqm", "required": True},
                        {"source": "facing", "target": "orientation"},
                        {"source": "floor", "target": "floor_info"},
                        {"source": "remark", "target": "highlights"},
                    ],
                    link_rules=[
                        {
                            "link_type_code": "community_has_house",
                            "direction": "in",
                            "peer_object_type_code": "community",
                            "peer_external_id_path": "community_code",
                            "ignore_missing_peer": False,
                            "replace_existing": True,
                        },
                        {
                            "link_type_code": "employee_manages_house",
                            "direction": "in",
                            "peer_object_type_code": "employee",
                            "peer_external_id_path": "agent_code",
                            "ignore_missing_peer": True,
                            "replace_existing": True,
                        },
                    ],
                    enabled=True,
                ),
            )
            print("[+] 创建示例 WebhookTrigger: erp_house_sync")
        else:
            print("[=] 示例 WebhookTrigger 已存在: erp_house_sync")

        # ------------------------------------------------------------------
        # 7. 尝试执行真实向量化同步（无外网/密钥异常时优雅跳过）
        # ------------------------------------------------------------------
        try:
            stats = await embedding_service.sync_tenant_embeddings(
                db, tenant.id, include_failed=True, limit=100
            )
            print(f"[+] 向量同步完成: {stats}")
        except Exception as exc:
            print(f"[!] 向量同步跳过（可稍后在前端点击重建向量）: {exc}")

    print("\n✅ 演示数据初始化完成！登录账号：tenant_code=realty_demo | username=demo_admin | password=Admin123!")


if __name__ == "__main__":
    asyncio.run(seed())
