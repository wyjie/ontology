import {
  BookOpen,
  Bot,
  ChevronDown,
  ChevronRight,
  ExternalLink,
  Loader2,
  MessageSquarePlus,
  Send,
  Settings2,
  ShieldAlert,
  Sparkles,
  Square,
  ThumbsDown,
  ThumbsUp,
  Trash2,
  User,
  Wrench,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import { useNavigate } from "react-router-dom";
import remarkGfm from "remark-gfm";
import { agentApi } from "@/api/agent";
import { ApiError } from "@/api/client";
import type { SseEvent } from "@/api/sse";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Label, Textarea } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import { cn, formatShortTime } from "@/lib/utils";
import { useAuthStore } from "@/stores/authStore";
import { useChatStore } from "@/stores/chatStore";
import { toast } from "@/stores/toastStore";
import type {
  ChatMessage,
  FeedbackCategory,
  KnowledgeCitation,
  MessageFeedback,
  PendingApprovalPayload,
  ToolStep,
} from "@/types/chat";
import { ApprovalInlineCard } from "./ApprovalInlineCard";

const BEIKE_STARTER_PROMPTS = [
  {
    label: "混合条件查房 + 找经纪人",
    text: "帮我查询总价在 200 万以内、幸福花园的三居室房源，并告诉我对应的主责经纪人和联系方式。",
  },
  {
    label: "语义找房推荐",
    text: "我想在望京找一套南北通透、离地铁近、适合家庭改善的三居室，请结合小区信息给我推荐并对比。",
  },
  {
    label: "触发需审批的调价动作",
    text: "请帮我把「幸福花园 3号楼2单元501」的挂牌总价调整为 188 万元，调价原因：业主置换急售让利 7 万。",
  },
];

const RD_STARTER_PROMPTS = [
  {
    label: "PRD 知识库溯源问答",
    text: "请结合知识库里 REQ-2501 的 PRD 和 V2.4 压测复盘报告，说明重复幂等键（ERR_DUP_409）与渠道 5s 超时（ERR_CHANNEL_TIMEOUT_504）分别怎么处理？请标注文档和章节出处。",
  },
  {
    label: "结合 PRD + 历史高危 Bug 提炼测试点",
    text: "帮我查一下「退款幂等与部分退款核心引擎重构 (REQ-2501)」挂载的需求文档以及本体中已归档的退款历史高危 Bug，综合输出本版本必须覆盖的高风险测试点清单。",
  },
  {
    label: "批量生成测试用例（触发 QA 审批）",
    text: "基于 REQ-2501 的 PRD 边界错误码和历史 BUG-2401/2402/2403，帮我生成 3 条 P0 核心测试用例，并调用批量生成用例动作挂接到该需求（等待我审批确认）。",
  },
  {
    label: "按模块图谱提报缺陷并指派开发（审批可改派）",
    text: "针对 REQ-2501 的「退款核心引擎」模块，压测发现高并发部分退款时偶发分布式锁等待超时，请帮我沿项目-开发关系查出负责该模块的主责开发并提报 P0 缺陷，挂起等我审批（我可能会改派其他开发）。",
  },
];

function extractMessageCitations(steps?: ToolStep[]): KnowledgeCitation[] {
  if (!steps || steps.length === 0) return [];
  const result: KnowledgeCitation[] = [];
  const seen = new Set<string>();
  for (const s of steps) {
    for (const c of s.citations || []) {
      const key = `${c.document_id}:${c.chunk_index}`;
      if (!seen.has(key)) {
        seen.add(key);
        result.push(c);
      }
    }
  }
  return result;
}

function KnowledgeCitationsStrip({
  citations,
  onOpenCitation,
}: {
  citations: KnowledgeCitation[];
  onOpenCitation: (c: KnowledgeCitation) => void;
}) {
  if (citations.length === 0) return null;
  return (
    <div className="rounded-xl border border-teal-500/25 bg-teal-500/5 px-3 py-2 space-y-1.5">
      <div className="flex items-center gap-1.5 text-[11px] font-medium text-teal-700 dark:text-teal-300">
        <BookOpen className="h-3.5 w-3.5 shrink-0" />
        <span>引用知识溯源（点击直达知识库定位原文分块）</span>
      </div>
      <div className="flex flex-wrap gap-1.5">
        {citations.map((c, idx) => (
          <button
            key={`${c.document_id}-${c.chunk_index}-${idx}`}
            type="button"
            onClick={() => onOpenCitation(c)}
            className="inline-flex items-center gap-1.5 rounded-lg border border-teal-500/30 bg-card px-2.5 py-1 text-[11px] text-foreground hover:border-primary hover:text-primary transition-colors max-w-full"
          >
            <span className="font-medium truncate max-w-[180px]">
              《{c.document_title}》
            </span>
            {c.section_title && (
              <span className="text-muted-foreground truncate max-w-[180px]">
                · {c.section_title}
              </span>
            )}
            {c.page_no && (
              <span className="font-mono text-[10px] text-muted-foreground shrink-0">
                P.{c.page_no}
              </span>
            )}
            <ExternalLink className="h-2.5 w-2.5 shrink-0 opacity-70" />
          </button>
        ))}
      </div>
    </div>
  );
}

const FEEDBACK_CATEGORIES: { value: FeedbackCategory; label: string }[] = [
  { value: "factual_error", label: "事实有误 / 幻觉" },
  { value: "bad_citation", label: "文档引用不准" },
  { value: "missing_info", label: "漏查关键信息" },
  { value: "approval_mismatch", label: "改派/审批不一致" },
  { value: "other", label: "其他问题" },
];

function MessageFeedbackBar({
  traceId,
  threadId,
  feedback,
  onSubmitted,
}: {
  traceId: string;
  threadId: string;
  feedback?: MessageFeedback | null;
  onSubmitted: (fb: MessageFeedback) => void;
}) {
  const [showNegForm, setShowNegForm] = useState(false);
  const [category, setCategory] = useState<FeedbackCategory>("factual_error");
  const [comment, setComment] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const submitScore = async (
    score: 1 | -1,
    cat?: FeedbackCategory | null,
    note?: string | null
  ) => {
    if (submitting) return;
    setSubmitting(true);
    try {
      await agentApi.submitFeedback({
        trace_id: traceId,
        thread_id: threadId,
        score,
        category: cat ?? null,
        comment: note?.trim() || null,
      });
      onSubmitted({ score, category: cat ?? null, comment: note?.trim() || null });
      setShowNegForm(false);
      toast.success(score === 1 ? "感谢反馈" : "已记录问题反馈并同步至观测平台");
    } catch (err) {
      toast.error("反馈提交失败", err instanceof ApiError ? err.message : String(err));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="space-y-2 pt-0.5">
      <div className="flex items-center justify-between gap-2 text-[11px] text-muted-foreground">
        <div className="flex items-center gap-1.5">
          {feedback ? (
            <Badge
              variant={feedback.score === 1 ? "success" : "warning"}
              className="text-[10px] font-normal gap-1"
            >
              {feedback.score === 1 ? (
                <>
                  <ThumbsUp className="h-2.5 w-2.5" />
                  已标记为有帮助
                </>
              ) : (
                <>
                  <ThumbsDown className="h-2.5 w-2.5" />
                  已反馈：
                  {FEEDBACK_CATEGORIES.find((c) => c.value === feedback.category)?.label ||
                    "问题回答"}
                </>
              )}
            </Badge>
          ) : (
            <>
              <button
                type="button"
                disabled={submitting}
                onClick={() => submitScore(1)}
                className="inline-flex items-center gap-1 rounded-md px-2 py-1 hover:bg-emerald-500/10 hover:text-emerald-600 transition-colors"
                title="回答准确有帮助"
              >
                <ThumbsUp className="h-3 w-3" />
                <span>有帮助</span>
              </button>
              <button
                type="button"
                disabled={submitting}
                onClick={() => setShowNegForm((v) => !v)}
                className={cn(
                  "inline-flex items-center gap-1 rounded-md px-2 py-1 transition-colors",
                  showNegForm
                    ? "bg-rose-500/10 text-rose-600"
                    : "hover:bg-rose-500/10 hover:text-rose-600"
                )}
                title="反馈事实偏差、引用错误或幻觉"
              >
                <ThumbsDown className="h-3 w-3" />
                <span>有问题</span>
              </button>
            </>
          )}
        </div>
        <span className="font-mono text-[10px] opacity-60" title={`Trace ID: ${traceId}`}>
          trace:{traceId.slice(0, 8)}
        </span>
      </div>

      {showNegForm && !feedback && (
        <div className="rounded-xl border border-rose-500/25 bg-rose-500/5 p-3 space-y-2.5">
          <div className="text-[11px] font-medium text-foreground">
            选择问题类型（将附带当前 Trace 进入防幻觉评测复盘池）：
          </div>
          <div className="flex flex-wrap gap-1.5">
            {FEEDBACK_CATEGORIES.map((c) => (
              <button
                key={c.value}
                type="button"
                onClick={() => setCategory(c.value)}
                className={cn(
                  "rounded-md border px-2 py-1 text-[11px] transition-colors",
                  category === c.value
                    ? "border-rose-500 bg-rose-500/15 text-rose-700 dark:text-rose-300 font-medium"
                    : "border-border bg-card text-muted-foreground hover:border-rose-400"
                )}
              >
                {c.label}
              </button>
            ))}
          </div>
          <Textarea
            value={comment}
            onChange={(e) => setComment(e.target.value)}
            placeholder="可选：简述哪条事实、实体或文档引用不准确..."
            className="min-h-[56px] text-xs bg-background"
          />
          <div className="flex items-center justify-end gap-2">
            <Button
              type="button"
              variant="ghost"
              size="xs"
              onClick={() => setShowNegForm(false)}
            >
              取消
            </Button>
            <Button
              type="button"
              size="xs"
              disabled={submitting}
              onClick={() => submitScore(-1, category, comment)}
            >
              {submitting ? <Loader2 className="h-3 w-3 animate-spin" /> : null}
              提交反馈
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}

function ToolStepsAccordion({ steps }: { steps: ToolStep[] }) {
  const [open, setOpen] = useState(false);
  if (steps.length === 0) return null;
  const anyRunning = steps.some((s) => s.status === "running");
  const anyWaiting = !anyRunning && steps.some((s) => s.status === "waiting_approval");

  return (
    <div className="rounded-lg border border-border bg-muted/40 text-xs overflow-hidden">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        className="w-full flex items-center justify-between gap-2 px-3 py-2 hover:bg-muted/70 transition-colors text-left"
      >
        <div className="flex items-center gap-2 min-w-0">
          {anyRunning ? (
            <Loader2 className="h-3.5 w-3.5 text-primary animate-spin shrink-0" />
          ) : anyWaiting ? (
            <ShieldAlert className="h-3.5 w-3.5 text-amber-500 shrink-0" />
          ) : (
            <Wrench className="h-3.5 w-3.5 text-primary shrink-0" />
          )}
          <span className="font-medium text-foreground/90">
            {anyRunning
              ? "正在调用本体工具推理..."
              : anyWaiting
                ? "已发起受控动作，等待人工审批确认"
                : `已完成 ${steps.length} 次本体工具调用`}
          </span>
          <div className="hidden sm:flex items-center gap-1 overflow-hidden">
            {steps.slice(0, 3).map((s) => (
              <Badge key={s.id} variant="outline" className="font-mono text-[10px]">
                {s.name}
              </Badge>
            ))}
          </div>
        </div>
        {open ? (
          <ChevronDown className="h-3.5 w-3.5 text-muted-foreground shrink-0" />
        ) : (
          <ChevronRight className="h-3.5 w-3.5 text-muted-foreground shrink-0" />
        )}
      </button>

      {open && (
        <div className="border-t border-border divide-y divide-border/60">
          {steps.map((step) => (
            <div key={step.id} className="p-3 space-y-1.5 bg-card/50">
              <div className="flex items-center justify-between gap-2">
                <span className="font-mono font-semibold text-[11px] text-primary">
                  {step.name}
                </span>
                <Badge
                  variant={
                    step.status === "running" || step.status === "waiting_approval"
                      ? "warning"
                      : step.status === "rejected"
                        ? "destructive"
                        : "success"
                  }
                >
                  {step.status === "running"
                    ? "执行中"
                    : step.status === "waiting_approval"
                      ? "待审批"
                      : step.status === "rejected"
                        ? "已拒绝"
                        : "已返回"}
                </Badge>
              </div>
              {step.args && (
                <div>
                  <div className="text-[10px] text-muted-foreground mb-0.5">入参：</div>
                  <pre className="rounded bg-muted p-2 font-mono text-[10px] overflow-x-auto max-h-28">
                    {JSON.stringify(step.args, null, 2)}
                  </pre>
                </div>
              )}
              {step.outputPreview && (
                <div>
                  <div className="text-[10px] text-muted-foreground mb-0.5">
                    返回结果预览：
                  </div>
                  <pre className="rounded bg-muted p-2 font-mono text-[10px] overflow-x-auto max-h-36 whitespace-pre-wrap break-all">
                    {step.outputPreview}
                  </pre>
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

export function AgentChatPane() {
  const { user, tenantCode } = useAuthStore();
  const navigate = useNavigate();
  const starterPrompts =
    tenantCode === "rd_studio" ? RD_STARTER_PROMPTS : BEIKE_STARTER_PROMPTS;
  const {
    sessions,
    activeThreadId,
    hydrate,
    createSession,
    selectSession,
    deleteSession,
    mutateSession,
    appendMessage,
    updateMessage,
  } = useChatStore();

  const [input, setInput] = useState("");
  const [allowActions, setAllowActions] = useState(true);
  const [customInstructions, setCustomInstructions] = useState("");
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [streaming, setStreaming] = useState(false);

  const abortRef = useRef<AbortController | null>(null);
  const bottomRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (user) {
      hydrate(`${user.tenant_id}:${user.id}`);
    }
  }, [user, hydrate]);

  const activeSession =
    sessions.find((s) => s.threadId === activeThreadId) || sessions[0] || null;

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [activeSession?.messages.length, streaming]);

  const bindSseHandlers = (threadId: string, assistantMsgId: string) => {
    return (evt: SseEvent) => {
      if (evt.event === "token") {
        const delta = String(evt.data.delta || "");
        if (!delta) return;
        updateMessage(threadId, assistantMsgId, (m) => ({
          ...m,
          content: m.content + delta,
        }));
      } else if (evt.event === "tool_call") {
        const step: ToolStep = {
          id: `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
          name: String(evt.data.name || "tool"),
          args: (evt.data.args as Record<string, unknown>) || {},
          status: "running",
        };
        updateMessage(threadId, assistantMsgId, (m) => ({
          ...m,
          toolSteps: [...(m.toolSteps || []), step],
        }));
      } else if (evt.event === "tool_result") {
        const name = String(evt.data.name || "");
        const preview = String(evt.data.output_preview || "");
        const citations = Array.isArray(evt.data.citations)
          ? (evt.data.citations as KnowledgeCitation[])
          : undefined;
        updateMessage(threadId, assistantMsgId, (m) => {
          const list = [...(m.toolSteps || [])];
          // 匹配最近一条同名的 running 工具调用
          for (let i = list.length - 1; i >= 0; i--) {
            if (list[i].name === name && list[i].status === "running") {
              list[i] = {
                ...list[i],
                outputPreview: preview,
                citations: citations || list[i].citations,
                status: "done",
              };
              return { ...m, toolSteps: list };
            }
          }
          list.push({
            id: `${Date.now()}-res`,
            name,
            outputPreview: preview,
            citations,
            status: "done",
          });
          return { ...m, toolSteps: list };
        });
      } else if (evt.event === "approval_required") {
        const payload = (evt.data.pending_approval || evt.data) as PendingApprovalPayload;
        const traceId = typeof evt.data.trace_id === "string" ? evt.data.trace_id : undefined;
        updateMessage(threadId, assistantMsgId, (m) => ({
          ...m,
          streaming: false,
          traceId: traceId || m.traceId,
          pendingApproval: payload,
          toolSteps: (m.toolSteps || []).map((s) =>
            s.status === "running" ? { ...s, status: "waiting_approval" } : s
          ),
        }));
        mutateSession(threadId, (s) => ({ ...s, status: "waiting_approval" }));
      } else if (evt.event === "done") {
        const finalAnswer = String(evt.data.answer || "");
        const traceId = typeof evt.data.trace_id === "string" ? evt.data.trace_id : undefined;
        updateMessage(threadId, assistantMsgId, (m) => ({
          ...m,
          content: finalAnswer || m.content,
          traceId: traceId || m.traceId,
          streaming: false,
          toolSteps: (m.toolSteps || []).map((s) =>
            s.status === "running" ? { ...s, status: "done" } : s
          ),
        }));
        mutateSession(threadId, (s) => ({ ...s, status: "idle" }));
      } else if (evt.event === "error") {
        const errText = String(evt.data.message || "流式响应发生错误");
        const traceId = typeof evt.data.trace_id === "string" ? evt.data.trace_id : undefined;
        updateMessage(threadId, assistantMsgId, (m) => ({
          ...m,
          streaming: false,
          traceId: traceId || m.traceId,
          error: errText,
          toolSteps: (m.toolSteps || []).map((s) =>
            s.status === "running" ? { ...s, status: "done" } : s
          ),
        }));
        mutateSession(threadId, (s) => ({ ...s, status: "idle" }));
      }
    };
  };

  const sendMessage = async (textOverride?: string) => {
    const text = (textOverride ?? input).trim();
    if (!text || streaming) return;

    const threadId = activeSession?.threadId || createSession();
    if (activeSession?.status === "waiting_approval") {
      toast.error("当前会话有待审批操作", "请先处理上方审批卡片，或新建一个会话");
      return;
    }

    setInput("");
    const userMsg: ChatMessage = {
      id: `u-${Date.now()}`,
      role: "user",
      content: text,
      createdAt: new Date().toISOString(),
    };
    const aiMsgId = `a-${Date.now() + 1}`;
    const aiMsg: ChatMessage = {
      id: aiMsgId,
      role: "assistant",
      content: "",
      toolSteps: [],
      streaming: true,
      createdAt: new Date().toISOString(),
    };

    appendMessage(threadId, userMsg);
    appendMessage(threadId, aiMsg);
    mutateSession(threadId, (s) => ({ ...s, status: "streaming" }));

    const controller = new AbortController();
    abortRef.current = controller;
    setStreaming(true);

    try {
      await agentApi.streamChat(
        {
          message: text,
          thread_id: threadId,
          allow_actions: allowActions,
          custom_instructions: customInstructions.trim() || null,
        },
        bindSseHandlers(threadId, aiMsgId),
        controller.signal
      );
    } catch (err) {
      if ((err as Error).name !== "AbortError") {
        const msg =
          err instanceof ApiError
            ? err.message
            : "无法连接 agent-runtime (:8081)，请确认服务已启动";
        updateMessage(threadId, aiMsgId, (m) => ({
          ...m,
          streaming: false,
          error: msg,
        }));
      } else {
        updateMessage(threadId, aiMsgId, (m) => ({ ...m, streaming: false }));
      }
      mutateSession(threadId, (s) => ({ ...s, status: "idle" }));
    } finally {
      setStreaming(false);
      abortRef.current = null;
    }
  };

  const handleResumeApproval = async (
    threadId: string,
    targetMsgId: string,
    decision: "approve" | "reject",
    editedParams: Record<string, unknown> | null,
    comment: string
  ) => {
    if (streaming) return;

    // 标记原卡片为已决议，同时把原消息里挂起待审批的工具步状态同步推进为 done / rejected，避免永久卡在“执行中”
    updateMessage(threadId, targetMsgId, (m) => ({
      ...m,
      approvalResolved: { decision, comment, editedParams },
      toolSteps: (m.toolSteps || []).map((s) =>
        s.status === "waiting_approval" || s.status === "running"
          ? {
              ...s,
              status: decision === "approve" ? "done" : "rejected",
              args:
                decision === "approve" && editedParams
                  ? { ...(s.args || {}), ...editedParams }
                  : s.args,
            }
          : s
      ),
    }));

    const followMsgId = `a-resume-${Date.now()}`;
    appendMessage(threadId, {
      id: followMsgId,
      role: "assistant",
      content: "",
      toolSteps: [],
      streaming: true,
      createdAt: new Date().toISOString(),
    });
    mutateSession(threadId, (s) => ({ ...s, status: "streaming" }));

    const controller = new AbortController();
    abortRef.current = controller;
    setStreaming(true);

    try {
      await agentApi.streamResumeChat(
        threadId,
        {
          decision,
          edited_params: editedParams,
          comment: comment || null,
        },
        bindSseHandlers(threadId, followMsgId),
        controller.signal
      );
      toast.success(decision === "approve" ? "已批准并继续执行" : "已拒绝该动作");
    } catch (err) {
      const msg = err instanceof ApiError ? err.message : String(err);
      updateMessage(threadId, followMsgId, (m) => ({
        ...m,
        streaming: false,
        error: msg,
      }));
      mutateSession(threadId, (s) => ({ ...s, status: "idle" }));
    } finally {
      setStreaming(false);
      abortRef.current = null;
    }
  };

  const stopStreaming = () => {
    abortRef.current?.abort();
  };

  return (
    <div className="flex h-full overflow-hidden">
      {/* 左侧多会话列表 */}
      <aside className="w-60 shrink-0 border-r border-border bg-card/40 flex flex-col overflow-hidden">
        <div className="p-3 border-b border-border">
          <Button
            size="sm"
            className="w-full justify-center"
            onClick={() => createSession()}
            disabled={streaming}
          >
            <MessageSquarePlus className="h-3.5 w-3.5" />
            新建本体对话
          </Button>
        </div>

        <div className="flex-1 overflow-y-auto p-2 space-y-1">
          {sessions.map((s) => {
            const active = s.threadId === activeSession?.threadId;
            return (
              <div
                key={s.threadId}
                onClick={() => !streaming && selectSession(s.threadId)}
                className={cn(
                  "group flex items-center justify-between gap-2 rounded-lg px-2.5 py-2 text-xs cursor-pointer transition-colors",
                  active
                    ? "bg-primary/10 text-primary font-medium"
                    : "text-muted-foreground hover:bg-accent hover:text-foreground"
                )}
              >
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-1.5">
                    {s.status === "waiting_approval" && (
                      <span
                        className="h-2 w-2 rounded-full bg-amber-500 shrink-0"
                        title="等待人工审批"
                      />
                    )}
                    <span className="truncate">{s.title}</span>
                  </div>
                  <div className="text-[10px] opacity-65 mt-0.5 font-mono">
                    {formatShortTime(s.updatedAt)} · {s.messages.length} 条
                  </div>
                </div>
                <button
                  onClick={(e) => {
                    e.stopPropagation();
                    if (!streaming) deleteSession(s.threadId);
                  }}
                  className="opacity-0 group-hover:opacity-100 rounded p-1 hover:bg-destructive/15 hover:text-destructive transition-opacity"
                  title="删除会话"
                >
                  <Trash2 className="h-3 w-3" />
                </button>
              </div>
            );
          })}
        </div>
      </aside>

      {/* 右侧对话主区 */}
      <div className="flex-1 flex flex-col min-w-0 overflow-hidden bg-background">
        {/* 会话控制条 */}
        <div className="flex items-center justify-between gap-3 border-b border-border bg-card/50 px-5 py-2 shrink-0 text-xs">
          <div className="flex items-center gap-2 min-w-0">
            <Sparkles className="h-3.5 w-3.5 text-primary shrink-0" />
            <span className="font-medium truncate">
              {activeSession?.title || "本体 Agent"}
            </span>
            <span className="hidden md:inline font-mono text-[10px] text-muted-foreground">
              thread:{activeSession?.threadId.slice(0, 10)}
            </span>
          </div>

          <div className="flex items-center gap-3 shrink-0">
            <div className="flex items-center gap-1.5">
              <Switch
                checked={allowActions}
                onCheckedChange={setAllowActions}
              />
              <span className="text-[11px] text-muted-foreground">允许调用写回 Action</span>
            </div>
            <Button
              variant="outline"
              size="xs"
              onClick={() => setSettingsOpen(true)}
            >
              <Settings2 className="h-3 w-3" />
              自定义指令{customInstructions.trim() ? " (已设)" : ""}
            </Button>
          </div>
        </div>

        {/* 消息流 */}
        <div className="flex-1 overflow-y-auto px-5 py-5">
          {!activeSession || activeSession.messages.length === 0 ? (
            <div className="mx-auto max-w-2xl pt-10 space-y-6">
              <div className="text-center space-y-2">
                <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl bg-primary/10 text-primary">
                  <Sparkles className="h-6 w-6" />
                </div>
                <h2 className="text-base font-semibold">企业本体自主智能体 (Agent Harness)</h2>
                <p className="text-xs text-muted-foreground leading-relaxed max-w-lg mx-auto">
                  DeepSeek 已实时注入当前租户的全部 ObjectType / LinkType / ActionType 元模型，并内置知识库双路混合召回（RAG）。你可以用自然语言检索本体图谱、溯源文档或发起受控写回审批动作。
                </p>
              </div>

              <div className="grid grid-cols-1 gap-2.5">
                {starterPrompts.map((p) => (
                  <button
                    key={p.label}
                    onClick={() => sendMessage(p.text)}
                    className="group rounded-xl border border-border bg-card p-3.5 text-left hover:border-primary/50 hover:shadow-sm transition-all"
                  >
                    <div className="text-xs font-semibold text-primary group-hover:underline">
                      {p.label}
                    </div>
                    <div className="text-xs text-muted-foreground mt-1 leading-relaxed">
                      {p.text}
                    </div>
                  </button>
                ))}
              </div>
            </div>
          ) : (
            <div className="mx-auto max-w-3xl space-y-5">
              {activeSession.messages.map((msg) => (
                <div
                  key={msg.id}
                  className={cn(
                    "flex gap-3",
                    msg.role === "user" ? "justify-end" : "justify-start"
                  )}
                >
                  {msg.role === "assistant" && (
                    <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-primary/15 text-primary mt-0.5">
                      <Bot className="h-4 w-4" />
                    </div>
                  )}

                  <div
                    className={cn(
                      "min-w-0 space-y-2.5",
                      msg.role === "user" ? "max-w-[78%]" : "flex-1 max-w-[88%]"
                    )}
                  >
                    {msg.role === "user" ? (
                      <div className="rounded-2xl rounded-tr-sm bg-primary px-4 py-2.5 text-sm text-primary-foreground shadow-sm whitespace-pre-wrap break-words">
                        {msg.content}
                      </div>
                    ) : (
                      <>
                        {msg.toolSteps && msg.toolSteps.length > 0 && (
                          <ToolStepsAccordion steps={msg.toolSteps} />
                        )}

                        {(msg.content || msg.streaming) && (
                          <div className="rounded-2xl rounded-tl-sm border border-border bg-card px-4 py-3 shadow-sm">
                            {msg.content ? (
                              <div className="markdown-body">
                                <ReactMarkdown remarkPlugins={[remarkGfm]}>
                                  {msg.content}
                                </ReactMarkdown>
                              </div>
                            ) : (
                              <div className="flex items-center gap-2 text-xs text-muted-foreground">
                                <Loader2 className="h-3.5 w-3.5 animate-spin text-primary" />
                                思考中...
                              </div>
                            )}
                          </div>
                        )}

                        <KnowledgeCitationsStrip
                          citations={extractMessageCitations(msg.toolSteps)}
                          onOpenCitation={(c) =>
                            navigate(
                              `/knowledge?docId=${encodeURIComponent(c.document_id)}&chunkIndex=${c.chunk_index}`
                            )
                          }
                        />

                        {msg.pendingApproval && (
                          <ApprovalInlineCard
                            approval={msg.pendingApproval}
                            resolved={msg.approvalResolved}
                            submitting={streaming}
                            onSubmit={(decision, editedParams, comment) =>
                              handleResumeApproval(
                                activeSession.threadId,
                                msg.id,
                                decision,
                                editedParams,
                                comment
                              )
                            }
                          />
                        )}

                        {msg.error && (
                          <div className="rounded-lg border border-rose-500/35 bg-rose-500/10 px-3.5 py-2.5 text-xs text-rose-600 dark:text-rose-300">
                            错误：{msg.error}
                          </div>
                        )}

                        {!msg.streaming && msg.traceId && msg.content && (
                          <MessageFeedbackBar
                            traceId={msg.traceId}
                            threadId={activeSession.threadId}
                            feedback={msg.feedback}
                            onSubmitted={(fb) =>
                              updateMessage(activeSession.threadId, msg.id, (m) => ({
                                ...m,
                                feedback: fb,
                              }))
                            }
                          />
                        )}
                      </>
                    )}
                  </div>

                  {msg.role === "user" && (
                    <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-secondary text-secondary-foreground mt-0.5">
                      <User className="h-4 w-4" />
                    </div>
                  )}
                </div>
              ))}
              <div ref={bottomRef} />
            </div>
          )}
        </div>

        {/* 底部输入框 */}
        <div className="border-t border-border bg-card/60 px-5 py-3 shrink-0">
          <div className="mx-auto max-w-3xl flex items-end gap-2">
            <Textarea
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  sendMessage();
                }
              }}
              placeholder={
                activeSession?.status === "waiting_approval"
                  ? "请先处理上方的待审批卡片..."
                  : "输入自然语言查询本体或发起业务指令...（Enter 发送，Shift+Enter 换行）"
              }
              disabled={streaming || activeSession?.status === "waiting_approval"}
              className="min-h-[44px] max-h-36 resize-none text-sm bg-background"
              rows={1}
            />
            {streaming ? (
              <Button
                variant="destructive"
                size="default"
                onClick={stopStreaming}
                className="shrink-0"
              >
                <Square className="h-3.5 w-3.5" />
                停止
              </Button>
            ) : (
              <Button
                size="default"
                onClick={() => sendMessage()}
                disabled={!input.trim() || activeSession?.status === "waiting_approval"}
                className="shrink-0"
              >
                <Send className="h-3.5 w-3.5" />
                发送
              </Button>
            )}
          </div>
        </div>
      </div>

      {/* 自定义系统指令弹窗 */}
      <Dialog open={settingsOpen} onOpenChange={setSettingsOpen}>
        <DialogContent size="md">
          <DialogHeader>
            <DialogTitle>自定义 Agent 业务指令</DialogTitle>
            <DialogDescription>
              该段说明将在每轮对话时通过 <code className="font-mono">custom_instructions</code>{" "}
              附加到 System Prompt 中。
            </DialogDescription>
          </DialogHeader>
          <DialogBody>
            <div className="space-y-1.5">
              <Label>附加业务口径 / 回复风格</Label>
              <Textarea
                value={customInstructions}
                onChange={(e) => setCustomInstructions(e.target.value)}
                placeholder="例如：输出房源对比时请用 Markdown 表格列出标题、总价、面积、朝向和经纪人电话。"
                className="min-h-[120px]"
              />
            </div>
          </DialogBody>
          <DialogFooter>
            <Button variant="outline" size="sm" onClick={() => setCustomInstructions("")}>
              清空
            </Button>
            <Button size="sm" onClick={() => setSettingsOpen(false)}>
              确定
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
