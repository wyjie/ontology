---
layout: home

hero:
  name: 企业本体平台
  text: 租户配置与开放集成指南
  tagline: 用「对象 · 关系 · 动作 · 知识 · 流程」零硬编码构建你的企业业务本体与受控 AI Agent 闭环
  actions:
    - theme: brand
      text: 15 分钟快速入门
      link: /guide/quickstart
    - theme: alt
      text: 核心元模型配置
      link: /modeling/object-type
    - theme: alt
      text: 研发管理实战蓝本
      link: /blueprints/rd-management

features:
  - icon: 🧱
    title: ObjectType 对象类型
    details: 9 种强类型字段、引用实体下拉、有限状态机（strict / warn）与语义向量化配置，一套元模型驱动表单、校验与 AI 认知。
    link: /modeling/object-type
    linkText: 查看对象配置详解
  - icon: 🔗
    title: LinkType 关系与边属性
    details: 显式方向与基数约束（1:1 / 1:N / M:N），支持在关系边上挂载业务属性（如开发在不同项目负责的模块与角色），1~3 跳图谱秒级穿透。
    link: /modeling/link-type
    linkText: 查看关系建模指南
  - icon: ⚡
    title: ActionType 受控写回动作
    details: 6 种声明式原子操作（含批量创建与可选建边）、模板链式引用、Human-in-the-Loop 审批改派与出站回调，让 AI 写回安全可控。
    link: /modeling/action-type
    linkText: 查看动作编排详解
  - icon: 📚
    title: 结构化知识库 & 混合 RAG
    details: 内置 MD / TXT 阅读顺序解析（可选对接外部解析服务扩展 DOCX / PDF），支持挂载至本体实体并沿图谱穿透检索，融合 pgvector + pg_trgm RRF、Query Rewrite 与 Rerank。
    link: /data-and-rag/knowledge-base
    linkText: 查看知识库指南
  - icon: 🔀
    title: Workflow 10 类节点编排
    details: 可视化画布自由串联 LLM、只读 Agent、本体查询、知识库检索、条件分支、人工审批与受控动作，支持草稿/发布版本冻结与事件自动触发。
    link: /automation/workflow-studio
    linkText: 查看流程编排手册
  - icon: 🔌
    title: 开放集成、MCP 与外部 Agent
    details: 内嵌 Streamable HTTP MCP 服务端（12 个通用工具）直连外部 IDE/Agent，支持入站 Webhook 零代码同步 ERP / HR / Jira 与公开 REST API 开放接入。
    link: /integration/mcp-server
    linkText: 查看 MCP 与开放接入
---

## 推荐阅读路线

```mermaid
flowchart LR
    A["1. 理解本体建模思维\n(/guide/overview)"] --> B["2. 15 分钟跑通闭环\n(/guide/quickstart)"]
    B --> C["3. 精通三要素配置\nObjectType / LinkType / ActionType"]
    C --> D["4. 挂载知识库与检索\nHybrid Search & RAG"]
    D --> E["5. 编排 Workflow 与审批\n10 类节点 + 事件触发"]
    E --> F["6. 对接外部系统与自有 Agent\nWebhook / 开放 API"]
```

::: tip 面向两类租户读者
- **业务实施 / 平台配置管理员**：优先阅读「入门与概念 → 核心元模型配置 → 行业实战蓝本」，文档已按控制台表单顺序拆解每个配置项与避坑点。
- **租户研发 / 集成工程师**：每章末尾均附完整 **JSON Schema 规范**、**模板表达式语法** 与可直接运行的 **`curl` 示例**，并可重点查阅「开放集成」章节。
:::
