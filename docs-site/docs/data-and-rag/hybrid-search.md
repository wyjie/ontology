# 语义与属性混合检索

本体混合检索接口 `POST /api/ontology/search`（控制台 **「对象浏览与图谱 → 混合语义检索 + 图谱」**）将三类检索能力合并在一次请求中完成：
1. **`pgvector` 语义向量召回**（自然语言查相似实体）；
2. **PostgreSQL JSONB 结构化属性过滤**（精准数值区间、枚举、数组包含）；
3. **多起点 1~3 跳合并图谱展开**（一次性把所有命中实体的关联邻居合并返回）。

---

## 1. 请求参数全览

| 字段 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `query` | `string \| null` | `null` | 自然语言语义查询（如 `"并发退款超额锁冲突"`）。**留空时退化为纯结构化过滤查询**（按 `updated_at` 倒序） |
| `object_type_codes` | `string[] \| null` | `null` | 限定检索的对象类型编码列表，如 `["bug"]` 或 `["requirement", "test_case"]` |
| `states` | `string[] \| null` | `null` | 限定生命周期状态列表，如 `["archived", "closed"]` |
| `property_filters` | `PropertyFilter[]` | `[]` | JSONB 属性过滤条件数组，多条条件按 **AND** 组合 |
| `top_k` | `int` | `10` | 最多返回的命中实体数（`1 ~ 50`） |
| `min_score` | `float` | `0.0` | 最低余弦相似度阈值（`0.0 ~ 1.0`，仅 `query` 非空时生效） |
| `expand_depth` | `int` | `0` | 对命中实体自动展开的图谱跳数（`0` 不展开，`1 ~ 3` 返回 `data.graph`） |
| `expand_direction` | `"out" \| "in" \| "both"` | `"both"` | 合并图谱的展开方向 |
| `expand_link_type_codes` | `string[] \| null` | `null` | 可选，仅沿指定关系编码展开子图 |
| `max_graph_nodes` | `int` | `100` | 合并子图最多返回的节点总数（`1 ~ 500`） |

---

## 2. 八种 JSONB 属性过滤操作符

每条 `property_filters` 项格式为 `{"field": "属性名", "op": "操作符", "value": 目标值}`：

| `op` | 含义 | 支持的值类型与底层优化 | 示例 |
| --- | --- | --- | --- |
| `eq` | 等于 | 任意标量或 `null`；非空时使用 JSONB `@>` 命中 GIN 索引 | `{"field": "priority", "op": "eq", "value": "P0"}` |
| `ne` | 不等于 | 任意标量或 `null` | `{"field": "status", "op": "ne", "value": "deprecated"}` |
| `in` | 属于枚举列表 | 非空数组，走 GIN 索引 | `{"field": "severity", "op": "in", "value": ["P0_blocker", "P1_critical"]}` |
| `contains` | 包含（字符串模糊或数组元素命中） | 非空标量；**同时匹配字符串 `ILIKE '%val%'` 与 JSON 数组包含该元素** | `{"field": "skills", "op": "contains", "value": "Go"}` |
| `gt` | 大于 (`>`) | 数值或 ISO 日期/时间字符串（自动校验 `jsonb_typeof` 防止脏值报错） | `{"field": "area", "op": "gt", "value": 90}` |
| `gte` | 大于等于 (`>=`) | 同上 | `{"field": "rooms", "op": "gte", "value": 3}` |
| `lt` | 小于 (`<`) | 同上 | `{"field": "total_price", "op": "lt", "value": 500}` |
| `lte` | 小于等于 (`<=`) | 同上 | `{"field": "total_price", "op": "lte", "value": 300}` |

---

## 3. 实战查询示例

### 示例 A：研发质量场景 — 语义检索已归档的高危退款历史 Bug 并展开 1 跳关联

```bash
curl -X POST "http://127.0.0.1:8080/api/ontology/search" \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "query": "高并发部分退款精度误差与超额退款",
    "object_type_codes": ["bug"],
    "states": ["archived", "closed"],
    "property_filters": [
      {"field": "severity", "op": "in", "value": ["P0_blocker", "P1_critical"]}
    ],
    "top_k": 5,
    "min_score": 0.35,
    "expand_depth": 1,
    "expand_direction": "both"
  }'
```

### 示例 B：纯结构化查询（不调用向量模型）— 查所有会 `Go` 且在岗的开发人员

```bash
curl -X POST "http://127.0.0.1:8080/api/ontology/search" \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "query": null,
    "object_type_codes": ["developer"],
    "states": ["active"],
    "property_filters": [
      {"field": "skills", "op": "contains", "value": "Go"}
    ],
    "top_k": 15,
    "expand_depth": 1
  }'
```

---

## 4. 界面上的「匹配百分比」是怎么算出来的？

在混合语义检索结果卡片右上角看到的如 `49.9%`、`62.3%` 绿色徽章，计算链路如下：

1. **实体侧**：按 `ObjectType.embedding_config.fields` 拼出 `embedding_text`（格式为 `字段中文名: 值`），经向量模型生成 1024 维向量存入 `objects.embedding`。
2. **查询侧**：将你的 `query` 实时转为 1024 维查询向量，在 PostgreSQL 中用 `pgvector` 的余弦距离运算符 `<=>` 计算距离 `distance = 1 - cosine_similarity`。
3. **得分换算**：后端计算 `score = clamp(1 - distance, 0, 1)`，前端展示为 `(score * 100).toFixed(1) + "%"`。

::: tip 如何正确理解与调优相似度得分？
- **它不是「关键词命中概率」**：对于 `text-embedding-v4` 等稠密向量模型，同领域语义相关文本的原始余弦相似度通常集中在 **`0.45 ~ 0.75`**，因此 `50%` 往往已经代表较强的语义相关性；不相关文本一般在 `0.20 ~ 0.35`。
- **想过滤低相关结果**：在 API 调用或 Workflow `ontology_query` 节点中合理设置 `min_score`（推荐 `0.35 ~ 0.45`）；控制台默认传 `0.0` 以便完整观察排序梯度。
- **想拉开得分区分度**：精简 `ObjectType.embedding_config.fields`，去掉邮箱、工号等无关字段，仅保留核心语义描述并执行 `force_rebuild=true` 重建向量。
:::
