# 结构化知识库与混合 RAG

企业业务除了结构化的实体和关系外，还有大量高价值的非结构化长文档（PRD 需求规格书、架构设计文档、压测与故障复盘报告、SOP 操作手册）。

平台内置了与本体图谱深度融合的 **知识库系统**：文档会按**人类阅读顺序**保护标题层级、表格与代码块进行切片，并可直接**挂载到具体本体对象实例**上，使检索与 AI 推理支持「沿图谱 N 跳穿透 + 双路混合召回 + 精排 + 邻近上下文补全」。

---

## 1. 文档解析与存储链路

```mermaid
flowchart LR
    U["上传 MD / TXT (内置)\n或 DOCX / PDF (外部解析)\n或在线编辑 Markdown"] --> S["Ontology Service\n存入 OSS 或本地存储"]
    S -- "DOC_PARSER_BASE_URL 为空\n(MD / TXT 开箱即用)" --> IN["内置阅读顺序解析器\n标题面包屑 / 表格 / 代码块保护"]
    S -- "配置了 DOC_PARSER_BASE_URL\n(支持 PDF / DOCX 异步解析)" --> EXT["外部文档解析服务\nPOST /internal/parse-jobs"]
    IN --> CB["双版本写入 knowledge_chunks\n生成 pgvector + pg_trgm 索引"]
    EXT -- "回调 /api/internal/knowledge/.../parsed" --> CB
    CB --> R["原子切换 active_version\n文档状态就绪 (ready)"]
```

- **支持的格式**：
  - **开箱即用（内置解析器）**：`.md` / `.markdown` / `.txt` 及在线 Markdown 编辑器（纯 Python 零额外依赖，完整识别 ATX 标题层级、中文章节标题、围栏代码块与 GFM 表格）。
  - **可选外部扩展（配置 `DOC_PARSER_BASE_URL`）**：`.docx`、`.pdf` 等富媒体格式，通过异步派发 `POST {DOC_PARSER_BASE_URL}/internal/parse-jobs` 并在解析完成后回调 `POST /api/internal/knowledge/documents/{doc_id}/parsed` 接入，支持双版本零停机替换分块。
- **分块保护策略**：切片时保留完整章节面包屑 `section_title`（如 `2. 退款接口契约 > 2.2 异常错误码`），并自动保护 Markdown 表格与代码块不被拦腰截断。
- **分块参数**：默认 `chunk_size = 800`（范围 `200 ~ 4000`），`chunk_overlap = 120`（范围 `0 ~ 800`，须小于 `chunk_size`）。

---

## 2. 将文档挂载到本体对象（图谱穿透核心）

每份知识文档可以挂载到 1 个或多个本体对象实例上（控制台：**「知识库 → 文档详情 → 挂载对象」** 或 **「对象详情抽屉 → 挂载文档」**），并声明挂载关系：

| `relation` 值 | 适用场景 | 研发管理示例 |
| --- | --- | --- |
| `primary` | 该实体的主定义文档 | 《V2.5 退款幂等 PRD》挂载至需求 `REQ-2501` 与版本 `v2.5.0` |
| `report` | 评审、测试、压测或复盘报告 | 《V2.4 压测与故障复盘报告》挂载至产品 `星云支付引擎` |
| `reference` | 参考规范、通用基线或外部协议 | 《支付渠道对账规范》挂载至多个模块或产品 |

### 图谱穿透检索的威力

当你针对需求 **`REQ-2501`** 发起知识库检索，并设置 `object_ids: ["<REQ_2501_UUID>"]` 与 `expand_depth: 2` 时：
1. 平台先从 `REQ-2501` 沿图谱展开 2 跳：`REQ-2501 → v2.5.0 → 星云支付引擎`；
2. 自动收集这条路径上所有实体挂载的文档：既拿到挂载在 `REQ-2501` 上的 **《V2.5 PRD》**，也穿透拿到挂载在产品上的 **《V2.4 历史压测复盘报告》**；
3. 精准屏蔽掉其他不相关产品的文档噪声，大幅提升大模型生成测试点与排障的准确率！

---

## 3. 混合召回策略详解（`POST /api/knowledge/search`）

区别于实体单路向量检索，知识库检索内置完整的 **企业级混合 RAG 流水线**：

| 参数 | 类型 | 默认值 | 作用与选型建议 |
| --- | --- | --- | --- |
| `query` | `string` | 必填 | 检索问题或关键词（1~2000 字符） |
| `search_mode` | `"hybrid" \| "vector" \| "keyword"` | `"hybrid"` | **`hybrid`（推荐）**：并行走 `pgvector` 语义召回 + `pg_trgm` 三元组关键词召回，再按 **RRF (`k=60`)** 融合排序；兼顾口语化语义与精确错误码（如 `ERR_REFUND_EXCEED_422`）命中 |
| `rewrite_query` | `bool` | `false` | 开启后调用轻量 LLM 将口语化长问题拆分为干净语义问句与精准关键词短语（复杂口语提问建议开启，精确词查可关闭省延迟） |
| `use_rerank` | `bool` | `false` | 开启后调用精排模型（如百炼 `gte-rerank-v2`）对候选重排；若未配置精排密钥，系统会平滑自动降级为 RRF 排序并透出 `rerank_note` |
| `neighbor_window` | `int` (`0 ~ 2`) | `1` | 命中分块后，自动向前后各拼接同文档、同章节的相邻块，生成完整 `expanded_content`，避免上下文断裂 |
| `object_ids` | `UUID[] \| null` | `null` | 限定文档所属本体对象范围；留空则在当前租户全部已就绪文档中检索 |
| `expand_depth` | `int` (`0 ~ 3`) | `0` | 配合 `object_ids` 使用，沿本体图谱向外穿透 1~3 跳收集关联文档 |
| `doc_types` | `string[] \| null` | `null` | 按文档类型过滤：`prd` / `test_report` / `design` / `manual` / `other` |
| `top_k` | `int` (`1 ~ 30`) | `8` | 最终返回的分块数量 |

---

## 4. API 调用示例

### 在线创建 Markdown 文档并挂载至需求

```bash
curl -X POST "http://127.0.0.1:8080/api/knowledge/documents/markdown" \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "title": "星云支付引擎 V2.5 退款幂等 PRD",
    "doc_type": "prd",
    "tags": ["V2.5", "退款", "REQ-2501"],
    "object_ids": ["<REQ_2501_UUID>"],
    "relation": "primary",
    "chunk_size": 750,
    "chunk_overlap": 100,
    "content": "# 退款幂等 PRD\n\n## 异常错误码\n- ERR_REFUND_EXCEED_422：累计退款超限"
  }'
```

### 按需求图谱 2 跳穿透执行混合检索

```bash
curl -X POST "http://127.0.0.1:8080/api/knowledge/search" \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "query": "ERR_REFUND_EXCEED_422 并发超退和浮点精度要求",
    "search_mode": "hybrid",
    "rewrite_query": false,
    "use_rerank": false,
    "neighbor_window": 1,
    "object_ids": ["<REQ_2501_UUID>"],
    "expand_depth": 2,
    "expand_direction": "both",
    "top_k": 6
  }'
```

返回的每条命中均包含 `document_title`、`section_title`、`page_no`、`vector_score`、`keyword_score`、`rrf_score`、`matched_channels` 与 `expanded_content`；在 AI 助手中调用 `search_knowledge` 时，前端会自动渲染可点击的 **文档引用角标**，一键侧滑预览命中的原始章节！
