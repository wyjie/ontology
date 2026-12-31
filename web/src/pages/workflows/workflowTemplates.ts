import type { NodeType, WorkflowGraph } from "@/types/workflow";

export interface NodeTypeMeta {
  type: NodeType;
  label: string;
  shortDesc: string;
  category: "flow" | "ai" | "ontology" | "logic";
  bgClass: string;
  textClass: string;
  dotClass: string;
  defaultConfig: () => Record<string, unknown>;
}

export const NODE_TYPE_META: Record<NodeType, NodeTypeMeta> = {
  start: {
    type: "start",
    label: "开始节点",
    shortDesc: "定义流程启动入参 Schema（注入 {{input}}）",
    category: "flow",
    bgClass: "bg-emerald-500/12",
    textClass: "text-emerald-700 dark:text-emerald-300",
    dotClass: "bg-emerald-500",
    defaultConfig: () => ({
      input_fields: [],
    }),
  },
  llm: {
    type: "llm",
    label: "LLM 推理节点",
    shortDesc: "调用 DeepSeek 生成文本或结构化 JSON",
    category: "ai",
    bgClass: "bg-indigo-500/12",
    textClass: "text-indigo-700 dark:text-indigo-300",
    dotClass: "bg-indigo-500",
    defaultConfig: () => ({
      system_prompt: "你是企业智能本体流程助手，请准确完成任务。",
      user_prompt: "请处理以下输入：{{input}}",
      inject_ontology_schema: false,
      output_format: "text",
      temperature: 0.1,
      output_key: "llm_result",
    }),
  },
  agent: {
    type: "agent",
    label: "自主 Agent 子图",
    shortDesc: "嵌入多步自主工具调用 Agent Loop",
    category: "ai",
    bgClass: "bg-violet-500/12",
    textClass: "text-violet-700 dark:text-violet-300",
    dotClass: "bg-violet-500",
    defaultConfig: () => ({
      prompt: "{{input}}",
      system_prompt: "",
      allow_actions: true,
      allowed_action_codes: null,
      max_steps: 6,
      output_key: "agent_answer",
    }),
  },
  ontology_query: {
    type: "ontology_query",
    label: "本体混合检索",
    shortDesc: "语义 + JSONB 过滤 + 多跳图谱展开",
    category: "ontology",
    bgClass: "bg-sky-500/12",
    textClass: "text-sky-700 dark:text-sky-300",
    dotClass: "bg-sky-500",
    defaultConfig: () => ({
      query_plan_var: "",
      query_expr: "{{input.question}}",
      object_type_codes: [],
      top_k: 10,
      expand_depth: 1,
      expand_direction: "both",
      output_key: "query_result",
    }),
  },
  ontology_action: {
    type: "ontology_action",
    label: "本体写回动作",
    shortDesc: "执行受控 ActionType 并支持人工审批",
    category: "ontology",
    bgClass: "bg-amber-500/12",
    textClass: "text-amber-700 dark:text-amber-300",
    dotClass: "bg-amber-500",
    defaultConfig: () => ({
      action_code: "",
      require_approval: false,
      params: {},
      output_key: "action_result",
    }),
  },
  knowledge_search: {
    type: "knowledge_search",
    label: "知识库检索 (RAG)",
    shortDesc: "双路混合召回文档并支持本体图谱作用域穿透",
    category: "ontology",
    bgClass: "bg-teal-500/12",
    textClass: "text-teal-700 dark:text-teal-300",
    dotClass: "bg-teal-500",
    defaultConfig: () => ({
      query_expr: "{{input.focus}}",
      object_ids_expr: "{{input.requirement_id}}",
      expand_depth: 1,
      expand_direction: "both",
      search_mode: "hybrid",
      rewrite_query: false,
      use_rerank: false,
      neighbor_window: 1,
      doc_types: null,
      top_k: 6,
      output_key: "kb_docs",
    }),
  },
  condition: {
    type: "condition",
    label: "条件分支路由",
    shortDesc: "按变量值路由至不同 condition_key 连线",
    category: "logic",
    bgClass: "bg-rose-500/12",
    textClass: "text-rose-700 dark:text-rose-300",
    dotClass: "bg-rose-500",
    defaultConfig: () => ({
      variable: "input.status",
      default_route: "default",
      cases: [{ op: "eq", value: "yes", route: "yes" }],
    }),
  },
  human_approval: {
    type: "human_approval",
    label: "人工审批节点",
    shortDesc: "LangGraph interrupt 挂起等待人工确认",
    category: "logic",
    bgClass: "bg-orange-500/12",
    textClass: "text-orange-700 dark:text-orange-300",
    dotClass: "bg-orange-500",
    defaultConfig: () => ({
      title: "请确认审批此流程节点",
      description: "请核对以下关键信息后点击通过或拒绝。",
      payload_expr: { input: "{{input}}" },
      output_key: "approval_result",
    }),
  },
  http: {
    type: "http",
    label: "HTTP 外部调用",
    shortDesc: "调用外部 ERP / 通知 / 业务 Webhook",
    category: "logic",
    bgClass: "bg-cyan-500/12",
    textClass: "text-cyan-700 dark:text-cyan-300",
    dotClass: "bg-cyan-500",
    defaultConfig: () => ({
      method: "POST",
      url: "https://httpbin.org/post",
      headers: { "Content-Type": "application/json" },
      body: { data: "{{input}}" },
      output_key: "http_result",
    }),
  },
  end: {
    type: "end",
    label: "结束节点",
    shortDesc: "汇总输出最终 output_mapping",
    category: "flow",
    bgClass: "bg-slate-500/15",
    textClass: "text-slate-700 dark:text-slate-300",
    dotClass: "bg-slate-500",
    defaultConfig: () => ({
      output_mapping: {},
    }),
  },
};

export const NODE_PALETTE_ORDER: NodeType[] = [
  "start",
  "llm",
  "agent",
  "ontology_query",
  "knowledge_search",
  "ontology_action",
  "condition",
  "human_approval",
  "http",
  "end",
];

export interface WorkflowTemplateDef {
  id: string;
  name: string;
  suggestedCode: string;
  description: string;
  sampleInput: Record<string, unknown>;
  graph: WorkflowGraph;
}

export const WORKFLOW_TEMPLATES: WorkflowTemplateDef[] = [
  {
    id: "blank",
    name: "空白画布",
    suggestedCode: "custom_workflow",
    description: "仅包含 Start 与 End 节点，自由拖拽搭建你的业务流程",
    sampleInput: { query: "测试输入" },
    graph: {
      nodes: [
        { id: "start", type: "start", name: "开始", position: { x: 100, y: 180 }, config: {} },
        { id: "end", type: "end", name: "结束", position: { x: 520, y: 180 }, config: {} },
      ],
      edges: [{ source: "start", target: "end" }],
    },
  },
  {
    id: "semantic_qa",
    name: "语义改写 + 混合查房推荐流",
    suggestedCode: "house_semantic_advisor",
    description:
      "先由 LLM 结合本体元模型将用户口语问题改写为结构化检索计划 JSON，再调用本体混合检索展开 2 跳图谱，最后生成推荐对比结论",
    sampleInput: {
      question: "帮我找总价 200 万以内、幸福花园附近南北通透的三居室，并附带经纪人联系方式",
    },
    graph: {
      nodes: [
        {
          id: "start",
          type: "start",
          name: "接收客户问题",
          position: { x: 60, y: 180 },
          config: {
            input_fields: [
              {
                name: "question",
                label: "客户找房需求",
                type: "string",
                required: true,
                default:
                  "帮我找总价 200 万以内、幸福花园附近南北通透的三居室，并附带经纪人联系方式",
                description: "自然语言找房或分析问题",
              },
            ],
          },
        },
        {
          id: "rewrite_llm",
          type: "llm",
          name: "问题改写 -> 检索计划",
          position: { x: 310, y: 180 },
          config: {
            system_prompt:
              "你是本体检索计划生成器。请根据用户问题和下方本体元模型，严格输出 JSON 对象（不要额外解释）：{\"query\": \"语义描述\", \"object_type_codes\": [\"house\"], \"property_filters\": [{\"field\": \"total_price\", \"op\": \"lte\", \"value\": 200}], \"top_k\": 8, \"expand_depth\": 2}。",
            user_prompt: "用户问题：{{input.question}}",
            inject_ontology_schema: true,
            output_format: "json",
            temperature: 0.0,
            output_key: "query_plan",
          },
        },
        {
          id: "search_houses",
          type: "ontology_query",
          name: "本体混合检索与图展开",
          position: { x: 580, y: 180 },
          config: {
            query_plan_var: "vars.query_plan",
            expand_depth: 2,
            expand_direction: "both",
            output_key: "search_res",
          },
        },
        {
          id: "answer_llm",
          type: "llm",
          name: "生成置业推荐报告",
          position: { x: 850, y: 180 },
          config: {
            system_prompt:
              "你是专业房产顾问。请基于检索命中的房源与关联小区/经纪人图谱数据，用清晰 Markdown 表格给出精准推荐，不要编造不存在的房源。",
            user_prompt:
              "客户原问题：{{input.question}}\n\n本体检索与图谱结果：{{vars.search_res}}",
            inject_ontology_schema: false,
            output_format: "text",
            temperature: 0.2,
            output_key: "final_answer",
          },
        },
        {
          id: "end",
          type: "end",
          name: "输出推荐报告",
          position: { x: 1120, y: 180 },
          config: {
            output_mapping: {
              query_plan: "{{vars.query_plan}}",
              answer: "{{vars.final_answer}}",
            },
          },
        },
      ],
      edges: [
        { source: "start", target: "rewrite_llm" },
        { source: "rewrite_llm", target: "search_houses" },
        { source: "search_houses", target: "answer_llm" },
        { source: "answer_llm", target: "end" },
      ],
    },
  },
  {
    id: "price_review",
    name: "房源调价智能复核流",
    suggestedCode: "house_price_review_v2",
    description:
      "先由 LLM 评估调价合理性，再执行需店长审批的 adjust_house_price 动作写回本体，支持审批通过/拒绝双分支",
    sampleInput: {
      house_id: "请替换为真实房源 UUID",
      new_price: 188,
      reason: "业主置换急售，降价 7 万元",
    },
    graph: {
      nodes: [
        {
          id: "start",
          type: "start",
          name: "接收调价申请",
          position: { x: 60, y: 180 },
          config: {
            input_fields: [
              {
                name: "house_id",
                label: "目标房源",
                type: "object_ref",
                object_type_code: "house",
                required: true,
                description: "选择需要调价的在售房源",
              },
              {
                name: "new_price",
                label: "新挂牌总价 (万元)",
                type: "float",
                required: true,
                default: 188,
              },
              {
                name: "reason",
                label: "调价原因",
                type: "string",
                required: true,
                default: "业主置换急售，降价 7 万元",
              },
            ],
          },
        },
        {
          id: "review_llm",
          type: "llm",
          name: "AI 市场合理性评估",
          position: { x: 310, y: 180 },
          config: {
            system_prompt: "你是房产价格风控专家，请简短评估该次调价是否合理并给出审批建议（100字内）。",
            user_prompt:
              "房源ID：{{input.house_id}}，新总价：{{input.new_price}} 万元，原因：{{input.reason}}",
            inject_ontology_schema: false,
            output_format: "text",
            temperature: 0.1,
            output_key: "ai_review",
          },
        },
        {
          id: "apply_price",
          type: "ontology_action",
          name: "执行挂牌调价（店长审批）",
          position: { x: 580, y: 180 },
          config: {
            action_code: "adjust_house_price",
            require_approval: true,
            params: {
              house_id: "{{input.house_id}}",
              new_price: "{{input.new_price}}",
              reason: "{{input.reason}}",
            },
            output_key: "action_result",
          },
        },
        {
          id: "end_ok",
          type: "end",
          name: "调价已完成",
          position: { x: 880, y: 110 },
          config: {
            output_mapping: {
              status: "approved",
              ai_review: "{{vars.ai_review}}",
              result: "{{vars.action_result}}",
            },
          },
        },
        {
          id: "end_reject",
          type: "end",
          name: "调价被驳回",
          position: { x: 880, y: 260 },
          config: {
            output_mapping: {
              status: "rejected",
              ai_review: "{{vars.ai_review}}",
              result: "{{vars.action_result}}",
            },
          },
        },
      ],
      edges: [
        { source: "start", target: "review_llm" },
        { source: "review_llm", target: "apply_price" },
        { source: "apply_price", target: "end_ok", condition_key: "approved" },
        { source: "apply_price", target: "end_reject", condition_key: "rejected" },
      ],
    },
  },
  {
    id: "onboarding_approval",
    name: "人工审批 + 自主 Agent 协同流",
    suggestedCode: "agent_approval_collab",
    description:
      "先由人工审批节点挂起确认业务申请，批准后路由至自主本体 Agent 子图自动执行核查与写回，驳回则直接归档结束",
    sampleInput: {
      applicant: "李明",
      request_summary: "申请核查幸福花园全部在售三居室并输出最新盘点清单",
    },
    graph: {
      nodes: [
        {
          id: "start",
          type: "start",
          name: "接收业务申请",
          position: { x: 60, y: 180 },
          config: {
            input_fields: [
              {
                name: "applicant",
                label: "申请人姓名",
                type: "string",
                required: true,
                default: "李明",
              },
              {
                name: "request_summary",
                label: "业务指令内容",
                type: "string",
                required: true,
                default: "申请核查幸福花园全部在售三居室并输出最新盘点清单",
              },
            ],
          },
        },
        {
          id: "mgr_approval",
          type: "human_approval",
          name: "店长人工审批",
          position: { x: 320, y: 180 },
          config: {
            title: "请审批业务指令执行申请",
            description: "确认通过后将由自主本体 Agent 执行后续盘点与核查。",
            payload_expr: {
              applicant: "{{input.applicant}}",
              request: "{{input.request_summary}}",
            },
            output_key: "approval_result",
          },
        },
        {
          id: "auto_agent",
          type: "agent",
          name: "自主本体 Agent 执行",
          position: { x: 620, y: 110 },
          config: {
            prompt: "审批已通过，请完成以下任务：{{input.request_summary}}",
            allow_actions: false,
            max_steps: 6,
            output_key: "agent_report",
          },
        },
        {
          id: "end_done",
          type: "end",
          name: "协同完成",
          position: { x: 920, y: 110 },
          config: {
            output_mapping: {
              approval: "{{vars.approval_result}}",
              report: "{{vars.agent_report}}",
            },
          },
        },
        {
          id: "end_rejected",
          type: "end",
          name: "审批拒绝结束",
          position: { x: 620, y: 270 },
          config: {
            output_mapping: {
              approval: "{{vars.approval_result}}",
            },
          },
        },
      ],
      edges: [
        { source: "start", target: "mgr_approval" },
        { source: "mgr_approval", target: "auto_agent", condition_key: "approved" },
        { source: "mgr_approval", target: "end_rejected", condition_key: "rejected" },
        { source: "auto_agent", target: "end_done" },
      ],
    },
  },
  {
    id: "rd_prd_to_test_cases",
    name: "PRD + 历史缺陷生成测试点与用例审批流",
    suggestedCode: "prd_to_test_cases_flow",
    description:
      "沿需求图谱召回挂载的 PRD 与测试报告，叠加本体已归档历史高危 Bug，由 LLM 生成结构化测试用例并经 QA 审批批量入库",
    sampleInput: {
      requirement_id: "",
      focus: "退款幂等、并发防超退、分位精度与渠道超时补偿",
    },
    graph: {
      nodes: [
        {
          id: "start",
          type: "start",
          name: "选择待测需求",
          position: { x: 60, y: 180 },
          config: {
            input_fields: [
              {
                name: "requirement_id",
                label: "目标需求",
                type: "object_picker",
                object_type_code: "requirement",
                required: true,
                description: "选定需求后自动沿图谱召回挂载的 PRD 与产品复盘报告",
              },
              {
                name: "focus",
                label: "测试关注重点",
                type: "string",
                required: true,
                default: "退款幂等、并发防超退与异常边界",
              },
            ],
          },
        },
        {
          id: "kb_prd",
          type: "knowledge_search",
          name: "召回关联 PRD 与复盘报告",
          position: { x: 310, y: 180 },
          config: {
            query_expr: "{{input.focus}}",
            object_ids_expr: "{{input.requirement_id}}",
            expand_depth: 2,
            expand_direction: "both",
            search_mode: "hybrid",
            rewrite_query: false,
            use_rerank: false,
            neighbor_window: 1,
            top_k: 6,
            output_key: "kb_docs",
          },
        },
        {
          id: "query_bugs",
          type: "ontology_query",
          name: "召回历史已归档高危缺陷",
          position: { x: 580, y: 180 },
          config: {
            query_expr: "{{input.focus}}",
            object_type_codes: ["bug"],
            states: ["archived", "closed"],
            top_k: 6,
            expand_depth: 0,
            output_key: "history_bugs",
          },
        },
        {
          id: "gen_cases",
          type: "llm",
          name: "生成测试点与结构化用例",
          position: { x: 850, y: 180 },
          config: {
            system_prompt:
              '你是资深 QA 架构师。请结合 PRD 文档片段与历史高危 Bug 根因，仅输出合法 JSON：{"summary":"...","test_points":["..."],"test_cases":[{"title":"...","priority":"P0","case_type":"boundary","preconditions":"...","steps":"...","expected_result":"...","source_note":"..."}]}',
            user_prompt:
              "测试重点：{{input.focus}}\n\n知识库文档：\n{{vars.kb_docs.hits}}\n\n历史高危缺陷：\n{{vars.history_bugs.hits}}",
            output_format: "json",
            temperature: 0.1,
            output_key: "qa_plan",
          },
        },
        {
          id: "save_cases",
          type: "ontology_action",
          name: "QA 审批批量入库用例",
          position: { x: 1120, y: 180 },
          config: {
            action_code: "batch_create_test_cases",
            require_approval: true,
            params: {
              requirement_id: "{{input.requirement_id}}",
              test_cases: "{{vars.qa_plan.test_cases}}",
            },
            output_key: "batch_result",
          },
        },
        {
          id: "end",
          type: "end",
          name: "输出生成结果",
          position: { x: 1390, y: 180 },
          config: {
            output_mapping: {
              summary: "{{vars.qa_plan.summary}}",
              test_points: "{{vars.qa_plan.test_points}}",
              created_result: "{{vars.batch_result}}",
            },
          },
        },
      ],
      edges: [
        { source: "start", target: "kb_prd" },
        { source: "kb_prd", target: "query_bugs" },
        { source: "query_bugs", target: "gen_cases" },
        { source: "gen_cases", target: "save_cases" },
        { source: "save_cases", target: "end" },
      ],
    },
  },
];
