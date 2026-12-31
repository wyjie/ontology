# 核心概念词典

本页汇总企业本体平台中高频出现的专业术语，便于配置管理员与集成开发者统一语言。

---

## 1. 元模型与数据层

| 术语 | 说明 |
| --- | --- |
| **Tenant（租户）** | 平台最高层级的逻辑隔离单元，通过 `tenant_code` 登录并由 `tenant_id` 强制隔离全部元模型、数据、知识库与流程。 |
| **ObjectType（对象类型）** | 业务实体的类定义（类似于表结构或类），包含 `properties_schema`、`title_field`、`state_config` 和 `embedding_config`。 |
| **LinkType（关系类型）** | 两类对象之间有向关系的定义，包含 `source_type_id`、`target_type_id`、`cardinality` 基数约束及可选的边属性 `properties_schema`。 |
| **OntologyObject（对象实例）** | 某个 `ObjectType` 下的具体实体节点（如「需求 REQ-2501」「开发人员张伟」），属性值存储在 PostgreSQL JSONB 中并受 Schema 严格校验。 |
| **OntologyLink（关系实例）** | 某个 `LinkType` 下连接两个具体对象实例的有向边（如 `星云支付引擎 —[product_has_developer]→ 张伟`），可携带结构化边属性。 |
| **`external_id`（外部业务主键）** | 上游系统（ERP / HR / Jira / GitLab）的唯一业务编号（如 `REQ_2501`、`EMP_1001`）。在同一租户 + 对象类型下全局唯一，用于 **幂等 Upsert** 与 Webhook 自动连线。 |
| **`version`（乐观锁版本号）** | 每个对象实例从 `1` 开始自增的版本号。并发更新时传入 `expected_version`，若已被他人抢先修改则拒绝覆盖，防止脏写。 |
| **`state`（生命周期状态）** | 从 `state_config.field` 冗余提取的实例当前状态值（如 `testing`、`open`、`archived`），支持数据库索引加速筛选与状态机流转校验。 |
| **`ref_object_type_code`（实体引用声明）** | 可配置在 `type="string"` 属性上的元数据，声明该字段存储某类本体对象的 UUID（如 `developer`）。控制台表单、审批卡片会自动将其渲染为可搜索对象下拉选择器。 |

---

## 2. 检索与知识库层

| 术语 | 说明 |
| --- | --- |
| **`embedding_text`（语义拼接文本）** | 按 `ObjectType.embedding_config.fields` 自动按 `字段中文名: 值` 拼接出的纯文本摘要，作为向量模型的输入。 |
| **余弦相似度（Cosine Similarity）** | 衡量查询向量与实体/文档向量语义接近程度的指标，取值 `0 ~ 1`（由 pgvector 余弦距离 `1 - distance` 换算）。 |
| **Knowledge Document（知识文档）** | 上传或在线编写的结构化长文档。默认由内置阅读顺序解析器直接解析 MD / TXT；配置外部文档解析服务（`DOC_PARSER_BASE_URL`）后可额外支持 DOCX / PDF。 |
| **Document Link（文档挂载）** | 将一份知识文档关联到一个或多个本体对象实例（关系类型为 `primary` / `reference` / `report`），用于实现按图谱范围精准检索文档。 |
| **图谱穿透检索（Graph-Scoped RAG）** | 知识库检索传入 `object_ids` 和 `expand_depth`（1~3 跳）时，平台先沿本体图谱收集邻居实体，再把这些实体挂载的全部文档纳入检索范围。 |
| **RRF（Reciprocal Rank Fusion）** | 倒数排名融合算法，将「向量语义召回」和「`pg_trgm` 关键词召回」两路排序结果按 `1 / (k + rank)` 无量纲融合，兼顾语义泛化与精确编号/错误码命中。 |
| **`neighbor_window`（邻近上下文窗口）** | 知识库命中某个分块时，自动向前后各补齐同章节相邻 `0~2` 个分块，避免表格或上下文被切碎。 |

---

## 3. 动作、编排与自动化层

| 术语 | 说明 |
| --- | --- |
| **ActionType（受控写回动作）** | 将一组本体写操作（新建/更新对象、新建/替换/删除边、批量创建）封装为声明式动作，统一做参数校验、事务落库、审计与审批拦截。 |
| **Human-in-the-Loop（人工审批中断）** | 当 `ActionType.require_approval=true` 或流程走到 `human_approval` 节点时，LangGraph 引擎持久化现场并进入 `waiting_approval` 挂起态，等待人工批准（可修改参数）或拒绝后恢复执行。 |
| **Workflow（编排流程）** | 基于可视化画布组装的有向图流程，包含 `draft_graph`（编辑草稿）与每次发布冻结的不可变 `WorkflowVersion`（保障在途审批单始终按原版本恢复）。 |
| **WorkflowTrigger（本体事件触发器）** | 监听本体内部变更事件（`object.created`、`object.state_changed` 等），满足 `filter_condition` 时自动按 `input_mapping` 触发已发布 Workflow。 |
| **WebhookTrigger（入站映射触发器）** | 面向外部上游系统的数据接入端点（`POST /api/hooks/{code}`），支持通过点号路径、值翻译表与自动建边规则把任意上游 JSON 零代码转为本体对象与关系。 |
| **API Key & Scope** | 面向外部系统、Webhook 与 MCP 客户端的静态访问密钥（前缀 `ont_`），以 SHA-256 哈希落库，支持细粒度权限范围（`scopes`）与随时吊销。 |
| **Streamable HTTP MCP** | 平台内嵌的标准化模型上下文协议入口（`POST /mcp`），允许 Cursor / Claude Code / 自研 Agent 凭租户 API Key 安全发现本体 Schema、检索图谱与知识库、执行受控写回动作。 |
