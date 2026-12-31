import {
  ArrowLeft,
  CheckCircle2,
  Clock,
  Edit3,
  History,
  Loader2,
  Play,
  RefreshCw,
  RotateCcw,
  ShieldAlert,
  Sparkles,
  Square,
  XCircle,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import { useNavigate, useParams, useSearchParams } from "react-router-dom";
import remarkGfm from "remark-gfm";
import { agentApi } from "@/api/agent";
import { ApiError } from "@/api/client";
import { ontologyApi } from "@/api/ontology";
import { workflowApi } from "@/api/workflow";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { Label } from "@/components/ui/input";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { cn, formatDateTime } from "@/lib/utils";
import { ApprovalInlineCard } from "@/pages/chat/ApprovalInlineCard";
import { toast } from "@/stores/toastStore";
import type { PendingApprovalPayload } from "@/types/chat";
import type { ObjectTypeOut } from "@/types/ontology";
import type {
  WorkflowGraph,
  WorkflowOut,
  WorkflowRunOut,
  WorkflowRunStatus,
  WorkflowVersionOut,
} from "@/types/workflow";
import { WorkflowInputForm } from "./WorkflowInputForm";

const STATUS_META: Record<
  WorkflowRunStatus,
  { label: string; variant: "warning" | "success" | "destructive" | "info" | "secondary" }
> = {
  waiting_approval: { label: "待人工审批", variant: "warning" },
  running: { label: "运行中", variant: "info" },
  completed: { label: "已完成", variant: "success" },
  rejected: { label: "已拒绝", variant: "destructive" },
  failed: { label: "执行失败", variant: "destructive" },
};

/** 尝试从最终 output 对象里提取最适合直接用 Markdown 展示的文本回答字段 */
function extractMarkdownHighlight(output: Record<string, unknown> | null): string | null {
  if (!output) return null;
  for (const key of ["answer", "final_answer", "report", "agent_report", "ai_review", "summary"]) {
    const val = output[key];
    if (typeof val === "string" && val.trim().length > 10) {
      return val;
    }
  }
  return null;
}

export function WorkflowRunPage() {
  const { workflowId } = useParams<{ workflowId: string }>();
  const [searchParams, setSearchParams] = useSearchParams();
  const navigate = useNavigate();

  const initialTab = searchParams.get("tab") === "history" ? "history" : "live";
  const [activeTab, setActiveTab] = useState(initialTab);

  const [workflow, setWorkflow] = useState<WorkflowOut | null>(null);
  const [publishedVersion, setPublishedVersion] = useState<WorkflowVersionOut | null>(null);
  const [objectTypes, setObjectTypes] = useState<ObjectTypeOut[]>([]);
  const [loading, setLoading] = useState(true);

  // 左侧表单入参
  const [inputPayload, setInputPayload] = useState<Record<string, unknown>>({});
  const [inputErr, setInputErr] = useState<string | null>(null);

  // 实时运行态
  const [running, setRunning] = useState(false);
  const [runId, setRunId] = useState<string | null>(null);
  const [runStatus, setRunStatus] = useState<
    "idle" | "running" | "waiting_approval" | "completed" | "rejected" | "failed"
  >("idle");
  const [completedNodeIds, setCompletedNodeIds] = useState<string[]>([]);
  const [waitingNodeId, setWaitingNodeId] = useState<string | null>(null);
  const [streamTokens, setStreamTokens] = useState("");
  const [pendingApproval, setPendingApproval] =
    useState<PendingApprovalPayload | null>(null);
  const [approvalResolved, setApprovalResolved] = useState<{
    decision: "approve" | "reject";
    comment?: string;
    editedParams?: Record<string, unknown> | null;
  } | null>(null);
  const [resuming, setResuming] = useState(false);
  const [finalOutput, setFinalOutput] = useState<Record<string, unknown> | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  // 右侧 Tab 2：该流程的历史运行记录
  const [historyFilter, setHistoryFilter] = useState<"all" | WorkflowRunStatus>("all");
  const [runs, setRuns] = useState<WorkflowRunOut[]>([]);
  const [runsTotal, setRunsTotal] = useState(0);
  const [runsLoading, setRunsLoading] = useState(false);
  const [resumingHistoryId, setResumingHistoryId] = useState<string | null>(null);

  const abortRef = useRef<AbortController | null>(null);

  const handleInputChange = useCallback(
    (payload: Record<string, unknown>, err: string | null) => {
      setInputPayload(payload);
      setInputErr(err);
    },
    []
  );

  const loadWorkflowMeta = useCallback(async () => {
    if (!workflowId) return;
    setLoading(true);
    try {
      const [wf, vers, ots] = await Promise.all([
        workflowApi.getWorkflow(workflowId),
        workflowApi.listVersions(workflowId),
        ontologyApi.listObjectTypes("active"),
      ]);
      setWorkflow(wf);
      setObjectTypes(ots);
      const pub =
        vers.find((v) => v.id === wf.published_version_id) || vers[0] || null;
      setPublishedVersion(pub);
    } catch (err) {
      toast.error("加载流程信息失败", err instanceof ApiError ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, [workflowId]);

  const loadRuns = useCallback(async () => {
    if (!workflowId) return;
    setRunsLoading(true);
    try {
      const res = await workflowApi.listRuns({
        workflow_id: workflowId,
        status: historyFilter === "all" ? undefined : historyFilter,
        page: 1,
        page_size: 30,
      });
      setRuns(res.items);
      setRunsTotal(res.total);
    } catch (err) {
      toast.error("加载运行记录失败", err instanceof ApiError ? err.message : String(err));
    } finally {
      setRunsLoading(false);
    }
  }, [workflowId, historyFilter]);

  useEffect(() => {
    loadWorkflowMeta();
  }, [loadWorkflowMeta]);

  useEffect(() => {
    loadRuns();
  }, [loadRuns]);

  const activeGraph: WorkflowGraph | null = useMemo(
    () => publishedVersion?.graph_json || workflow?.draft_graph || null,
    [publishedVersion, workflow]
  );

  const resetLive = () => {
    setRunId(null);
    setRunStatus("idle");
    setCompletedNodeIds([]);
    setWaitingNodeId(null);
    setStreamTokens("");
    setPendingApproval(null);
    setApprovalResolved(null);
    setFinalOutput(null);
    setErrorMsg(null);
  };

  const handleStartRun = async () => {
    if (!workflow || running) return;
    if (workflow.status !== "published") {
      toast.error("流程尚未发布", "请先进入编排画布发布冻结版本后再运行");
      return;
    }
    if (inputErr) {
      toast.error("请完善启动参数", inputErr);
      return;
    }

    resetLive();
    setActiveTab("live");
    setRunning(true);
    setRunStatus("running");
    const controller = new AbortController();
    abortRef.current = controller;

    try {
      await agentApi.streamWorkflowRun(
        workflow.id,
        inputPayload,
        (evt) => {
          if (evt.event === "run_started") {
            setRunId(String(evt.data.run_id || ""));
          } else if (evt.event === "node_end") {
            const nid = String(evt.data.node_id || "");
            if (nid) {
              setCompletedNodeIds((prev) =>
                prev.includes(nid) ? prev : [...prev, nid]
              );
            }
          } else if (evt.event === "token") {
            const delta = String(evt.data.delta || "");
            if (delta) setStreamTokens((prev) => prev + delta);
          } else if (evt.event === "approval_required") {
            const payload = (evt.data.pending_approval || evt.data) as PendingApprovalPayload;
            setPendingApproval(payload);
            setWaitingNodeId(payload.node_id || null);
            setRunStatus("waiting_approval");
          } else if (evt.event === "done") {
            const st = String(evt.data.status || "completed");
            setRunStatus(st === "rejected" ? "rejected" : "completed");
            setFinalOutput((evt.data.output as Record<string, unknown>) || {});
          } else if (evt.event === "error") {
            setRunStatus("failed");
            setErrorMsg(String(evt.data.message || "执行失败"));
          }
        },
        controller.signal
      );
      await loadRuns();
    } catch (err) {
      if ((err as Error).name !== "AbortError") {
        setRunStatus("failed");
        setErrorMsg(err instanceof ApiError ? err.message : String(err));
      }
    } finally {
      setRunning(false);
      abortRef.current = null;
    }
  };

  const handleResumeLive = async (
    decision: "approve" | "reject",
    editedParams: Record<string, unknown> | null,
    comment: string
  ) => {
    if (!runId) return;
    setResuming(true);
    try {
      const updated = await agentApi.resumeWorkflowRun(runId, {
        decision,
        edited_params: editedParams,
        comment: comment || null,
      });
      setApprovalResolved({ decision, comment, editedParams });
      setWaitingNodeId(null);

      const traces = (updated.node_traces as { node_id?: string }[]) || [];
      setCompletedNodeIds((prev) => {
        const s = new Set(prev);
        traces.forEach((t) => t.node_id && s.add(t.node_id));
        return Array.from(s);
      });

      const st = String(updated.status || "completed");
      if (st === "waiting_approval" && updated.pending_approval) {
        setPendingApproval(updated.pending_approval as PendingApprovalPayload);
        setApprovalResolved(null);
        setRunStatus("waiting_approval");
      } else {
        setRunStatus(st === "rejected" ? "rejected" : "completed");
        setFinalOutput((updated.output_data as Record<string, unknown>) || {});
      }
      toast.success(decision === "approve" ? "审批通过，流程已恢复完成" : "审批已驳回");
      await loadRuns();
    } catch (err) {
      toast.error("审批恢复失败", err instanceof ApiError ? err.message : String(err));
    } finally {
      setResuming(false);
    }
  };

  const handleResumeHistory = async (
    targetRunId: string,
    decision: "approve" | "reject",
    editedParams: Record<string, unknown> | null,
    comment: string
  ) => {
    setResumingHistoryId(targetRunId);
    try {
      await agentApi.resumeWorkflowRun(targetRunId, {
        decision,
        edited_params: editedParams,
        comment: comment || null,
      });
      toast.success(decision === "approve" ? "审批已通过" : "审批已驳回");
      await loadRuns();
    } catch (err) {
      toast.error("提交审批失败", err instanceof ApiError ? err.message : String(err));
    } finally {
      setResumingHistoryId(null);
    }
  };

  const markdownHighlight = useMemo(
    () => extractMarkdownHighlight(finalOutput),
    [finalOutput]
  );

  if (loading) {
    return (
      <div className="flex h-full items-center justify-center gap-2 text-xs text-muted-foreground">
        <Loader2 className="h-4 w-4 animate-spin text-primary" />
        加载流程运行工作台...
      </div>
    );
  }

  if (!workflow) {
    return (
      <div className="p-6">
        <Card>
          <EmptyState
            icon={<XCircle className="h-6 w-6" />}
            title="流程不存在或无权访问"
            action={
              <Button size="sm" onClick={() => navigate("/workflows")}>
                返回流程列表
              </Button>
            }
          />
        </Card>
      </div>
    );
  }

  const graphNodes = activeGraph?.nodes || [];

  return (
    <div className="flex h-full flex-col overflow-hidden">
      {/* 顶部应用导航条 */}
      <div className="flex items-center justify-between gap-3 border-b border-border bg-card/70 px-5 py-2.5 shrink-0 flex-wrap">
        <div className="flex items-center gap-2.5 min-w-0">
          <Button
            size="xs"
            variant="ghost"
            onClick={() => navigate("/workflows")}
            className="text-muted-foreground hover:text-foreground"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            返回列表
          </Button>
          <div className="h-4 w-px bg-border" />
          <div className="min-w-0 flex items-center gap-2 flex-wrap">
            <h2 className="text-sm font-semibold truncate">{workflow.name}</h2>
            <Badge variant="outline" className="font-mono text-[10px]">
              {workflow.code}
            </Badge>
            {publishedVersion && (
              <Badge variant="success" className="font-mono text-[10px]">
                线上版本 v{publishedVersion.version_no}
              </Badge>
            )}
          </div>
        </div>

        <div className="flex items-center gap-2">
          <Button
            size="xs"
            variant="outline"
            onClick={() => navigate(`/workflows/${workflow.id}/edit`)}
          >
            <Edit3 className="h-3 w-3" />
            编辑画布
          </Button>
        </div>
      </div>

      {/* 主双栏：左侧运行表单 + 右侧实时输出与历史监控 */}
      <div className="flex flex-1 min-h-0 overflow-hidden flex-col lg:flex-row">
        {/* 左栏：启动参数表单区 */}
        <aside className="w-full lg:w-[380px] shrink-0 border-b lg:border-b-0 lg:border-r border-border bg-card/40 flex flex-col overflow-hidden">
          <div className="flex-1 overflow-y-auto p-5 space-y-4">
            {workflow.description && (
              <div className="rounded-lg border border-border bg-muted/30 p-3 text-xs text-muted-foreground leading-relaxed">
                {workflow.description}
              </div>
            )}

            {workflow.status !== "published" && (
              <div className="rounded-lg border border-amber-500/40 bg-amber-500/10 p-3 text-xs text-amber-700 dark:text-amber-300">
                当前流程仍处于草稿状态，请先点击右上角「编辑画布」完成校验发布后再运行。
              </div>
            )}

            <WorkflowInputForm
              graph={activeGraph}
              objectTypes={objectTypes}
              disabled={running}
              onChange={handleInputChange}
            />
          </div>

          <div className="border-t border-border bg-card/80 p-4 flex items-center gap-2 shrink-0">
            {running ? (
              <Button
                variant="destructive"
                className="flex-1"
                onClick={() => abortRef.current?.abort()}
              >
                <Square className="h-3.5 w-3.5" />
                停止执行
              </Button>
            ) : (
              <Button
                className="flex-1"
                disabled={workflow.status !== "published"}
                onClick={handleStartRun}
              >
                <Play className="h-3.5 w-3.5" />
                立即运行流程
              </Button>
            )}
            {runStatus !== "idle" && !running && (
              <Button variant="outline" size="icon" onClick={resetLive} title="重置结果">
                <RotateCcw className="h-4 w-4" />
              </Button>
            )}
          </div>
        </aside>

        {/* 右栏：实时运行输出 + 该流程专属历史记录 */}
        <div className="flex-1 flex flex-col min-w-0 overflow-hidden bg-background">
          <Tabs
            value={activeTab}
            onValueChange={(v) => {
              setActiveTab(v);
              setSearchParams(v === "history" ? { tab: "history" } : {});
            }}
            className="flex flex-1 flex-col overflow-hidden"
          >
            <div className="flex items-center justify-between border-b border-border bg-card/50 px-5 py-2 shrink-0">
              <TabsList>
                <TabsTrigger value="live">
                  <Sparkles className="h-3.5 w-3.5" />
                  实时运行输出
                </TabsTrigger>
                <TabsTrigger value="history">
                  <History className="h-3.5 w-3.5" />
                  历史运行记录 ({runsTotal})
                </TabsTrigger>
              </TabsList>

              {activeTab === "history" && (
                <Button
                  size="xs"
                  variant="outline"
                  onClick={loadRuns}
                  disabled={runsLoading}
                >
                  <RefreshCw className={`h-3 w-3 ${runsLoading ? "animate-spin" : ""}`} />
                  刷新
                </Button>
              )}
            </div>

            {/* Tab 1：实时运行与原地审批 */}
            <TabsContent value="live" className="flex-1 overflow-y-auto p-5 space-y-4">
              {/* 流程节点实时进度条 */}
              {graphNodes.length > 0 && (
                <Card className="p-3.5 space-y-2">
                  <div className="flex items-center justify-between text-xs">
                    <span className="font-medium text-muted-foreground">节点执行进度</span>
                    {runId && (
                      <span className="font-mono text-[10px] text-muted-foreground">
                        Run ID: {runId}
                      </span>
                    )}
                  </div>
                  <div className="flex items-center gap-2 flex-wrap">
                    {graphNodes.map((n, idx) => {
                      const done = completedNodeIds.includes(n.id);
                      const waiting = waitingNodeId === n.id;
                      return (
                        <div key={n.id} className="flex items-center gap-2">
                          <div
                            className={cn(
                              "inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-xs transition-all",
                              done
                                ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300 font-medium"
                                : waiting
                                  ? "border-amber-500 bg-amber-500/12 text-amber-700 dark:text-amber-300 font-medium animate-pulse"
                                  : "border-border bg-muted/30 text-muted-foreground"
                            )}
                          >
                            {done ? (
                              <CheckCircle2 className="h-3 w-3" />
                            ) : waiting ? (
                              <ShieldAlert className="h-3 w-3" />
                            ) : (
                              <span className="h-1.5 w-1.5 rounded-full bg-muted-foreground/50" />
                            )}
                            <span>{n.name}</span>
                          </div>
                          {idx < graphNodes.length - 1 && (
                            <span className="text-muted-foreground/50 text-xs">→</span>
                          )}
                        </div>
                      );
                    })}
                  </div>
                </Card>
              )}

              {runStatus === "idle" ? (
                <Card>
                  <EmptyState
                    icon={<Play className="h-6 w-6" />}
                    title="填写左侧启动参数并点击「立即运行流程」"
                    description="运行过程将实时推送每个节点的执行状态、LLM 流式输出以及人工审批卡片。"
                  />
                </Card>
              ) : (
                <div className="space-y-4">
                  {/* 状态条 */}
                  <div className="flex items-center gap-2 text-xs">
                    {runStatus === "running" && (
                      <Badge variant="info" className="gap-1">
                        <Loader2 className="h-3 w-3 animate-spin" />
                        流程执行中...
                      </Badge>
                    )}
                    {runStatus === "waiting_approval" && (
                      <Badge variant="warning" className="gap-1">
                        <ShieldAlert className="h-3 w-3" />
                        流程已挂起，等待人工审批
                      </Badge>
                    )}
                    {runStatus === "completed" && (
                      <Badge variant="success" className="gap-1">
                        <CheckCircle2 className="h-3 w-3" />
                        执行完成
                      </Badge>
                    )}
                    {(runStatus === "rejected" || runStatus === "failed") && (
                      <Badge variant="destructive" className="gap-1">
                        <XCircle className="h-3 w-3" />
                        {runStatus === "rejected" ? "审批已拒绝" : "执行失败"}
                      </Badge>
                    )}
                  </div>

                  {/* 原地审批卡片 */}
                  {pendingApproval && (
                    <ApprovalInlineCard
                      approval={pendingApproval}
                      resolved={approvalResolved}
                      submitting={resuming}
                      onSubmit={handleResumeLive}
                    />
                  )}

                  {/* 流式或最终 Markdown 结论 */}
                  {(markdownHighlight || streamTokens) && (
                    <Card className="p-4 space-y-2">
                      <Label>执行结果报告</Label>
                      <div className="markdown-body">
                        <ReactMarkdown remarkPlugins={[remarkGfm]}>
                          {markdownHighlight || streamTokens}
                        </ReactMarkdown>
                      </div>
                    </Card>
                  )}

                  {/* 结构化完整输出 JSON */}
                  {finalOutput && (
                    <Card className="p-4 space-y-2">
                      <Label>完整结构化输出 (output)</Label>
                      <pre className="rounded-lg border border-border bg-muted/40 p-3 font-mono text-[11px] overflow-x-auto max-h-72 whitespace-pre-wrap break-all">
                        {JSON.stringify(finalOutput, null, 2)}
                      </pre>
                    </Card>
                  )}

                  {errorMsg && (
                    <div className="rounded-xl border border-rose-500/35 bg-rose-500/10 p-4 text-xs text-rose-600 dark:text-rose-300">
                      执行异常：{errorMsg}
                    </div>
                  )}
                </div>
              )}
            </TabsContent>

            {/* Tab 2：该流程专属运行历史 */}
            <TabsContent value="history" className="flex-1 overflow-y-auto p-5 space-y-4">
              <div className="flex items-center gap-1.5 flex-wrap">
                {(
                  [
                    ["all", "全部"],
                    ["waiting_approval", "待审批"],
                    ["completed", "已完成"],
                    ["rejected", "已拒绝"],
                    ["failed", "失败"],
                  ] as const
                ).map(([st, label]) => (
                  <Button
                    key={st}
                    size="xs"
                    variant={historyFilter === st ? "default" : "outline"}
                    onClick={() => setHistoryFilter(st)}
                  >
                    {label}
                  </Button>
                ))}
              </div>

              {runsLoading ? (
                <div className="flex items-center justify-center py-16 gap-2 text-xs text-muted-foreground">
                  <Loader2 className="h-4 w-4 animate-spin" />
                  加载运行记录...
                </div>
              ) : runs.length === 0 ? (
                <Card>
                  <EmptyState
                    icon={<Clock className="h-6 w-6" />}
                    title="暂无运行记录"
                    description="触发运行该流程后，每次执行的入参、节点耗时轨迹与审批结果都会完整留痕。"
                  />
                </Card>
              ) : (
                <div className="space-y-3">
                  {runs.map((run) => {
                    const sm = STATUS_META[run.status] || {
                      label: run.status,
                      variant: "secondary" as const,
                    };
                    return (
                      <Card key={run.id} className="p-4 space-y-3">
                        <div className="flex items-center justify-between gap-2 flex-wrap">
                          <div className="flex items-center gap-2 flex-wrap">
                            <Badge variant={sm.variant}>{sm.label}</Badge>
                            <Badge variant="outline" className="text-[10px]">
                              触发：{run.trigger_type}
                            </Badge>
                            <span className="font-mono text-[11px] text-muted-foreground">
                              {run.id.slice(0, 12)}
                            </span>
                          </div>
                          <span className="font-mono text-[11px] text-muted-foreground">
                            {formatDateTime(run.started_at)}
                          </span>
                        </div>

                        {run.node_traces && run.node_traces.length > 0 && (
                          <div className="flex items-center gap-1.5 flex-wrap">
                            {run.node_traces.map((tr, i) => (
                              <Badge
                                key={i}
                                variant={
                                  tr.status === "completed"
                                    ? "success"
                                    : tr.status === "failed" || tr.status === "rejected"
                                      ? "destructive"
                                      : "secondary"
                                }
                                className="font-mono text-[10px]"
                              >
                                {String(tr.name || tr.node_id || `step_${i}`)}
                                {tr.duration_ms !== undefined
                                  ? ` · ${String(tr.duration_ms)}ms`
                                  : ""}
                              </Badge>
                            ))}
                          </div>
                        )}

                        {run.status === "waiting_approval" && run.pending_approval && (
                          <ApprovalInlineCard
                            approval={run.pending_approval as PendingApprovalPayload}
                            submitting={resumingHistoryId === run.id}
                            onSubmit={(decision, editedParams, comment) =>
                              handleResumeHistory(run.id, decision, editedParams, comment)
                            }
                          />
                        )}

                        <details className="rounded-lg border border-border bg-muted/30 p-2.5 text-xs">
                          <summary className="cursor-pointer font-medium text-muted-foreground">
                            查看入参 / 输出载荷
                          </summary>
                          <pre className="mt-2 font-mono text-[11px] overflow-x-auto max-h-56">
                            {JSON.stringify(
                              {
                                input_data: run.input_data,
                                output_data: run.output_data,
                                error_message: run.error_message,
                              },
                              null,
                              2
                            )}
                          </pre>
                        </details>
                      </Card>
                    );
                  })}
                </div>
              )}
            </TabsContent>
          </Tabs>
        </div>
      </div>
    </div>
  );
}
