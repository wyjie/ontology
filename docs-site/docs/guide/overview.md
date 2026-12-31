# 平台概览与本体建模思维

企业本体平台（Enterprise Ontology Platform）以 **「业务语义层 + 关系图谱 + 非结构化知识库 + 受控写回动作 + 智能编排引擎」** 为核心，帮助不同行业的租户在不改平台一行代码的前提下，将分散的业务系统、文档规范与 AI 决策连接成可审计、可审批、可持续演进的数字孪生底座。

---

## 1. 为什么传统数据库 + 通用 RAG 不够用？

| 传统痛点 | 企业本体平台的解法 |
| --- | --- |
| 业务数据散落在 ERP、Jira、Excel、文档中，AI 只能查零散文本，看不到上下文关系 | 用 **ObjectType（对象）** 与 **LinkType（关系）** 沉淀结构化业务图谱，并将 **知识文档** 直接挂载到具体实体上，AI 一次查询即可沿关系穿透上下文 |
| 大模型直接操作数据库或写接口风险高，容易产生幻觉或脏数据 | 所有写操作统一收口为声明式 **ActionType（受控动作）**，内置强 Schema 校验、状态机约束、乐观锁、全量审计与 **Human-in-the-Loop 人工审批改派** |
| 换一个行业（如从房产交易换到研发质量管理）就要重写大量硬编码接口和前端表单 | 平台完全 **元模型驱动（Zero-Hardcoding）**：新建对象、关系、动作后，前端表单、图谱、搜索、审批下拉选人、Agent 工具集自动生效 |

---

## 2. 平台五层能力全景

```mermaid
flowchart TB
    subgraph L1["1. 元模型定义层（Schema Studio）"]
        OT["ObjectType\n对象类型 + 状态机 + 向量配置"]
        LT["LinkType\n有向关系 + 基数 + 边属性"]
        AT["ActionType\n声明式写回动作 + 人工审批"]
    end

    subgraph L2["2. 数据图谱与知识底座"]
        OBJ["Objects & Links\nJSONB 实例 + 1~3 跳图谱 + 审计事件"]
        KB["Knowledge Base\nMD / DOCX / PDF 解析分块 + 实体挂载"]
    end

    subgraph L3["3. 检索引擎"]
        HS["本体混合检索\npgvector 语义 + JSONB 过滤 + 图展开"]
        RAG["知识库混合 RAG\n向量 + pg_trgm RRF + Rewrite + Rerank"]
    end

    subgraph L4["4. 智能编排与执行引擎（Agent Runtime）"]
        CHAT["自主 AI 助手\n多轮工具推理 + 知识引用角标"]
        WF["Workflow 10 类节点画布\n草稿/冻结版本 + 审批中断/恢复"]
        TRIG["WorkflowTrigger\n本体事件自动驱动"]
    end

    subgraph L5["5. 外部系统与租户生态"]
        WH["入站 Webhook 映射\n零代码幂等同步上游系统"]
        EXT["租户自有应用 / 外部 Agent\n通过公开 API 双向协作"]
    end

    L1 --> L2 --> L3 --> L4
    L5 <--> L2
    L5 <--> L4
```

---

## 3. 五大核心要素的职责边界

在动手配置之前，先明确五个核心概念各自管什么，避免把所有信息都塞进一个对象里：

1. **`ObjectType`（名词 — 业务实体是什么）**
   - 描述一类独立存在的业务实体及其静态/动态属性、生命周期状态和语义搜索字段。
   - 例子：研发管理中的「产品 `product`」「需求 `requirement`」「测试用例 `test_case`」「缺陷 `bug`」「开发人员 `developer`」；房产场景中的「小区 `community`」「房源 `house`」「经纪人 `employee`」。
2. **`LinkType`（介词/关系 — 实体之间怎么连）**
   - 描述两类对象之间的有向语义关联、基数限制（`1:1` / `1:N` / `M:N`），以及**仅在这段关系上成立的边属性**。
   - 例子：「产品 `product` —[`product_has_developer`]→ 开发人员 `developer`」，且在**边上**记录该开发在这个项目里负责哪些 `modules`（模块列表）以及 `role`（主责 `owner` / 协开发 `contributor`）。
3. **`ActionType`（动词 — 允许对本体做什么受控变更）**
   - 把“建对象 + 建/换关系 + 更新状态”封装为一个原子、可校验、可审批、可回调外部系统的业务动作。
   - 例子：`submit_bug`（新建缺陷 + 关联需求 + 指派开发 + 可选关联来源用例，开启人工审批允许改派开发）、`batch_create_test_cases`（QA 一次审批批量创建多条用例并挂接需求）。
4. **`Knowledge Document`（长文本证据 — 详细规范与历史报告）**
   - 承载 PRD 文档、压测报告、操作手册、法规条文等非结构化/半结构化长文档，并可**挂载到具体本体对象**上。当检索需求 `REQ-2501` 时，设置 `expand_depth=2` 可自动把挂载在所属版本和产品上的报告一并召回。
5. **`Workflow`（编排流程 — 多步骤自动化协同）**
   - 当一项业务需要串联「查知识库 → 查图谱 → 大模型分析 → 条件分支 → 人工审批 → 受控写回」时，通过可视化画布编排为可发布、版本冻结的确定性流程。

---

## 4. 多租户隔离与安全设计

平台原生面向多租户架构，每个租户拥有完全隔离的命名空间：

- **数据强隔离**：所有对象类型、关系类型、实例、边、知识文档、分块、动作、流程、审计事件与对话记忆（LangGraph Checkpointer）均绑定 `tenant_id`，跨租户无法互访。
- **角色权限**：租户内区分两类基础角色：
  - `admin`（租户管理员）：可配置元模型（ObjectType / LinkType / ActionType）、管理 API Key、配置 Webhook 映射、编辑并发布 Workflow。
  - `member`（普通业务成员）：可浏览检索数据与图谱、上传与检索知识库、使用 AI 助手、运行已发布 Workflow 及处理人工审批。
- **全链路审计**：所有通过控制台、Webhook、Action 或 Agent 发起的实例与关系变更，都会自动写入 `events` 审计表，记录 `actor_type`（`user` / `webhook` / `agent` / `system`）、`actor_id` 与字段级 `diff`。
