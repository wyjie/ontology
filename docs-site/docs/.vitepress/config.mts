import { defineConfig } from "vitepress";

export default defineConfig({
  lang: "zh-CN",
  title: "企业本体平台 · 租户文档中心",
  description:
    "面向企业租户配置管理员与集成开发者的完整建模、检索、知识库 RAG、Workflow 编排与开放接入指南",
  lastUpdated: true,
  cleanUrls: true,
  markdown: {
    config(md) {
      // 1. 为行内代码自动添加 v-pre，确保 `{{input.xxx}}` / `{{step_0.object_id}}` 按原样展示不被 Vue 解析
      const defaultCodeInline = md.renderer.rules.code_inline;
      md.renderer.rules.code_inline = (tokens, idx, options, env, self) => {
        const rendered = defaultCodeInline
          ? defaultCodeInline(tokens, idx, options, env, self)
          : `<code>${md.utils.escapeHtml(tokens[idx].content)}</code>`;
        return rendered.replace("<code", "<code v-pre");
      };

      // 2. 原生将 ```mermaid 代码块转为客户端 <MermaidDiagram> 组件，避免第三方插件的 CJS 预构建报错
      const defaultFence = md.renderer.rules.fence;
      md.renderer.rules.fence = (tokens, idx, options, env, self) => {
        const token = tokens[idx];
        const info = (token.info || "").trim();
        if (info === "mermaid") {
          const encoded = encodeURIComponent(token.content);
          return `<MermaidDiagram code="${encoded}" />\n`;
        }
        return defaultFence
          ? defaultFence(tokens, idx, options, env, self)
          : self.renderToken(tokens, idx, options);
      };
    },
  },
  head: [["meta", { name: "theme-color", content: "#2563eb" }]],
  themeConfig: {
    siteTitle: "本体平台 · 租户手册",
    outline: {
      level: [2, 3],
      label: "本页目录",
    },
    docFooter: {
      prev: "上一节",
      next: "下一节",
    },
    lastUpdated: {
      text: "最后更新",
    },
    darkModeSwitchLabel: "主题模式",
    sidebarMenuLabel: "章节导航",
    returnToTopLabel: "回到顶部",
    search: {
      provider: "local",
      options: {
        translations: {
          button: {
            buttonText: "搜索文档",
            buttonAriaLabel: "搜索文档",
          },
          modal: {
            noResultsText: "未找到相关文档内容",
            resetButtonTitle: "清除搜索条件",
            footer: {
              selectText: "选择",
              navigateText: "切换",
              closeText: "关闭",
            },
          },
        },
      },
    },
    nav: [
      { text: "快速开始", link: "/guide/overview" },
      { text: "核心建模", link: "/modeling/object-type" },
      { text: "检索与知识库", link: "/data-and-rag/hybrid-search" },
      { text: "编排与审批", link: "/automation/workflow-studio" },
      { text: "开放集成", link: "/integration/auth-and-api" },
      { text: "行业蓝本", link: "/blueprints/rd-management" },
    ],
    sidebar: [
      {
        text: "入门与概念",
        collapsed: false,
        items: [
          { text: "平台概览与建模思维", link: "/guide/overview" },
          { text: "15 分钟快速入门", link: "/guide/quickstart" },
          { text: "核心概念词典", link: "/guide/concepts" },
        ],
      },
      {
        text: "核心元模型配置（重点）",
        collapsed: false,
        items: [
          { text: "元模型设计总览与规范", link: "/modeling/" },
          { text: "ObjectType 对象类型详解", link: "/modeling/object-type" },
          { text: "LinkType 关系类型详解", link: "/modeling/link-type" },
          { text: "ActionType 受控动作详解", link: "/modeling/action-type" },
        ],
      },
      {
        text: "数据、图谱与知识库 RAG",
        collapsed: false,
        items: [
          { text: "实例维护、图谱探索与审计", link: "/data-and-rag/objects-and-graph" },
          { text: "语义与属性混合检索", link: "/data-and-rag/hybrid-search" },
          { text: "结构化知识库与混合 RAG", link: "/data-and-rag/knowledge-base" },
        ],
      },
      {
        text: "智能编排与自动化",
        collapsed: false,
        items: [
          { text: "Workflow 10 类节点编排指南", link: "/automation/workflow-studio" },
          { text: "AI 助手对话与人工审批", link: "/automation/agent-and-approval" },
          { text: "本体事件驱动触发器", link: "/automation/event-triggers" },
        ],
      },
      {
        text: "外部系统与 Agent 接入",
        collapsed: false,
        items: [
          { text: "开放 API 与鉴权规范", link: "/integration/auth-and-api" },
          { text: "Streamable HTTP MCP 协议接入", link: "/integration/mcp-server" },
          { text: "入站 Webhook 零代码映射", link: "/integration/inbound-webhook" },
          { text: "租户自有应用与外部 Agent 实战", link: "/integration/external-agent" },
        ],
      },
      {
        text: "行业实战蓝本与 FAQ",
        collapsed: false,
        items: [
          { text: "蓝本一：研发质量管理全流程", link: "/blueprints/rd-management" },
          { text: "蓝本二：房产交易与协作", link: "/blueprints/real-estate" },
          { text: "最佳实践与高频排错 FAQ", link: "/blueprints/best-practices-faq" },
        ],
      },
    ],
    footer: {
      message: "企业多租户本体平台 · 租户配置与开放集成文档",
      copyright: "Ontology Platform Tenant Documentation",
    },
  },
});
