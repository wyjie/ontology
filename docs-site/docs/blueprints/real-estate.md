# 行业蓝本二：房产交易与经纪人协作（`realty_demo`）

为了展示平台「完全元模型驱动、零行业硬编码」的通用能力，本蓝本呈现一套与研发管理截然不同的行业建模：**星河房产交易与经纪人作业本体**。

> 演示租户编码：`realty_demo` ｜ 管理员：`demo_admin / Admin123!` ｜ 经纪人：`broker_li / Broker123!`

---

## 1. 业务图谱模型（ER 图）

```mermaid
erDiagram
    community ||--o{ house : "community_has_house (1:N)"
    employee ||--o{ house : "employee_manages_house (1:N)"
    house ||--o{ follow_up : "house_has_follow_up (1:N)"
    employee ||--o{ follow_up : "employee_writes_follow_up (1:N)"
```

---

## 2. 关键建模对比（研发管理 vs 房产交易）

尽管行业完全不同，但复用的全部是同一套平台原语：

| 平台能力 | 研发质量管理 (`rd_studio`) | 房产交易 (`realty_demo`) |
| --- | --- | --- |
| **核心实体 `ObjectType`** | `product` / `release` / `requirement` / `test_case` / `bug` / `developer` | `community`（小区）/ `house`（房源）/ `employee`（经纪人）/ `follow_up`（跟进记录） |
| **状态机 `state_config`** | 版本严格流转 `planning → developing → testing → released` | 员工 `signing → active → resigned`；房源 `draft → listed → under_contract → sold` |
| **混合语义 + JSONB 检索** | 查「并发退款精度丢失」+ `severity in [P0, P1]` + `state=archived` | 查「近地铁南北通透适合刚需的三居室」+ `total_price <= 450` + `rooms >= 3` + 展开小区与经纪人 |
| **一对多换绑 `replace_link`** | 缺陷主责开发改派 | 经纪人离职交接：用 `replace_link`（`direction: "in"`）将房源无缝转给新经纪人并自动写入交接 `follow_up` |
| **Workflow 智能审批** | `prd_to_test_cases`（批量入库用例）、`test_failure_to_bug`（缺陷定责指派） | `house_price_review`（房源调价智能复核流：对比同小区挂牌均价 → LLM 评估风险 → 人工审批调价落库） |
| **入站 Webhook 同步** | 对接 Jira / GitLab 需求与缺陷 | 对接 HR 系统推送员工入离职、房源系统推送挂牌变更（`value_map` 翻译中文状态 + `replace_existing` 自动换小区/经纪人） |

---

## 3. 典型场景：语义 + 数值过滤找房并联动图谱

在房产交易场景中，经纪人可以直接在控制台混合检索或 AI 助手中输入自然语言：

> 「帮我找朝阳区近地铁、采光好、总价 500 万以内的三居室在售房源，并列出每套房源所属小区和负责经纪人」

底层对应的混合检索请求：

```json
{
  "query": "朝阳区 近地铁 采光好 南北通透 刚需三居室",
  "object_type_codes": ["house"],
  "states": ["listed"],
  "property_filters": [
    {"field": "total_price", "op": "lte", "value": 500},
    {"field": "rooms", "op": "gte", "value": 3}
  ],
  "top_k": 10,
  "min_score": 0.3,
  "expand_depth": 1,
  "expand_direction": "both"
}
```

一次请求即完成向量排序、JSONB 价格/户型精准过滤，并将每套命中房源的 `community` 与 `employee` 节点合并返回。
