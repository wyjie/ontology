import { Handle, type Node, type NodeProps, Position } from "@xyflow/react";
import {
  BookOpen,
  Bot,
  CheckCircle2,
  Flag,
  GitBranch,
  Globe,
  Play,
  Search,
  ShieldAlert,
  Sparkles,
  Zap,
} from "lucide-react";
import { cn } from "@/lib/utils";
import type { GraphNode, NodeType } from "@/types/workflow";
import { NODE_TYPE_META } from "./workflowTemplates";

export type NodeRuntimeStatus = "idle" | "completed" | "waiting_approval" | "error";

export interface WorkflowCanvasNodeData extends Record<string, unknown> {
  graphNode: GraphNode;
  runtimeStatus?: NodeRuntimeStatus;
}

const NODE_ICONS: Record<NodeType, React.ComponentType<{ className?: string }>> = {
  start: Play,
  llm: Sparkles,
  agent: Bot,
  ontology_query: Search,
  knowledge_search: BookOpen,
  ontology_action: Zap,
  condition: GitBranch,
  human_approval: ShieldAlert,
  http: Globe,
  end: Flag,
};

function summarizeNodeConfig(node: GraphNode): string {
  const cfg = node.config || {};
  switch (node.type) {
    case "start":
      return "入口参数 → {{input}}";
    case "llm":
      return `${cfg.output_format === "json" ? "JSON" : "文本"} · 输出 → ${String(cfg.output_key || node.id)}`;
    case "agent":
      return `${cfg.allow_actions ? "可写回" : "只读"} · max ${String(cfg.max_steps || 8)} 步`;
    case "ontology_query":
      return cfg.query_plan_var
        ? `计划变量: ${String(cfg.query_plan_var)}`
        : `检索: ${String(cfg.query_expr || "结构化过滤").slice(0, 22)}`;
    case "ontology_action":
      return cfg.action_code
        ? `Action: ${String(cfg.action_code)}${cfg.require_approval ? " (需审批)" : ""}`
        : "⚠ 未选择 ActionType";
    case "knowledge_search":
      return `${String(cfg.search_mode || "hybrid")} · Top-${String(cfg.top_k || 6)}${
        cfg.object_ids_expr ? ` · 图谱${String(cfg.expand_depth ?? 0)}跳` : ""
      }`;
    case "condition":
      return `判断: ${String(cfg.variable || "未配置变量")}`;
    case "human_approval":
      return String(cfg.title || "人工中断确认").slice(0, 24);
    case "http":
      return `${String(cfg.method || "POST")} ${String(cfg.url || "未配置 URL").slice(0, 20)}`;
    case "end":
      return Object.keys((cfg.output_mapping as Record<string, unknown>) || {}).length > 0
        ? "自定义输出映射"
        : "输出全部上下文 vars";
    default:
      return "";
  }
}

export function WorkflowNodeCard({
  data,
  selected,
}: NodeProps<Node<WorkflowCanvasNodeData>>) {
  const { graphNode, runtimeStatus = "idle" } = data;
  const meta = NODE_TYPE_META[graphNode.type];
  const Icon = NODE_ICONS[graphNode.type] || Sparkles;
  const summary = summarizeNodeConfig(graphNode);

  return (
    <div
      className={cn(
        "w-[228px] rounded-xl border bg-card shadow-sm transition-all overflow-hidden",
        selected && "border-primary ring-2 ring-primary/30 shadow-md",
        !selected && runtimeStatus === "idle" && "border-border hover:border-primary/45",
        runtimeStatus === "completed" &&
          "border-emerald-500 ring-2 ring-emerald-500/30 shadow-md",
        runtimeStatus === "waiting_approval" &&
          "border-amber-500 ring-2 ring-amber-500/40 shadow-md animate-pulse",
        runtimeStatus === "error" && "border-rose-500 ring-2 ring-rose-500/35"
      )}
    >
      {graphNode.type !== "start" && (
        <Handle
          type="target"
          position={Position.Left}
          className="!h-2.5 !w-2.5 !bg-primary !border-2 !border-card"
        />
      )}
      {graphNode.type !== "end" && (
        <Handle
          type="source"
          position={Position.Right}
          className="!h-2.5 !w-2.5 !bg-primary !border-2 !border-card"
        />
      )}

      {/* 顶部类型条 */}
      <div
        className={cn(
          "flex items-center justify-between gap-2 px-3 py-2 border-b border-border/70",
          meta.bgClass
        )}
      >
        <div className="flex items-center gap-1.5 min-w-0">
          <Icon className={cn("h-3.5 w-3.5 shrink-0", meta.textClass)} />
          <span className={cn("text-[11px] font-semibold truncate", meta.textClass)}>
            {meta.label}
          </span>
        </div>
        <div className="flex items-center gap-1 shrink-0">
          {runtimeStatus === "completed" && (
            <CheckCircle2 className="h-3.5 w-3.5 text-emerald-500" />
          )}
          {runtimeStatus === "waiting_approval" && (
            <ShieldAlert className="h-3.5 w-3.5 text-amber-500" />
          )}
          <span className="font-mono text-[10px] text-muted-foreground max-w-[78px] truncate">
            {graphNode.id}
          </span>
        </div>
      </div>

      {/* 节点名称与配置摘要 */}
      <div className="px-3 py-2.5 space-y-1">
        <div className="text-xs font-semibold text-foreground truncate">
          {graphNode.name}
        </div>
        <div className="text-[11px] text-muted-foreground truncate font-mono">
          {summary}
        </div>
      </div>
    </div>
  );
}
