import {
  AlertTriangle,
  CheckCircle2,
  Loader2,
  Play,
  RotateCcw,
  Square,
  XCircle,
} from "lucide-react";
import { useCallback, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { agentApi } from "@/api/agent";
import { ApiError } from "@/api/client";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Label } from "@/components/ui/input";
import { ApprovalInlineCard } from "@/pages/chat/ApprovalInlineCard";
import { toast } from "@/stores/toastStore";
import type { PendingApprovalPayload } from "@/types/chat";
import type { ObjectTypeOut } from "@/types/ontology";
import type { WorkflowGraph, WorkflowOut } from "@/types/workflow";
import { WorkflowInputForm } from "./WorkflowInputForm";
import type { NodeRuntimeStatus } from "./WorkflowNodeCard";

interface WorkflowRunDrawerProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  workflow: WorkflowOut | null;
  currentGraph: WorkflowGraph;
  objectTypes: ObjectTypeOut[];
  isDirty: boolean;
  isAdmin: boolean;
  onSaveAndPublish: () => Promise<boolean>;
  onNodeStatusChange: (statuses: Record<string, NodeRuntimeStatus>) => void;
}

export function WorkflowRunDrawer({
  open,
  onOpenChange,
  workflow,
  currentGraph,
  objectTypes,
  isDirty,
  isAdmin,
  onSaveAndPublish,
  onNodeStatusChange,
}: WorkflowRunDrawerProps) {
  const [inputPayload, setInputPayload] = useState<Record<string, unknown>>({});
  const [inputErr, setInputErr] = useState<string | null>(null);

  const [running, setRunning] = useState(false);
  const [runId, setRunId] = useState<string | null>(null);
  const [runStatus, setRunStatus] = useState<
    "idle" | "running" | "waiting_approval" | "completed" | "rejected" | "failed"
  >("idle");
  const [completedNodes, setCompletedNodes] = useState<string[]>([]);
  const [streamTokens, setStreamTokens] = useState("");
  const [pendingApproval, setPendingApproval] =
    useState<PendingApprovalPayload | null>(null);
  const [approvalResolved, setApprovalResolved] = useState<{
    decision: "approve" | "reject";
    comment?: string;
    editedParams?: Record<string, unknown> | null;
  } | null>(null);
  const [resuming, setResuming] = useState(false);
  const [finalOutput, setFinalOutput] = useState<Record<string, unknown> | null>(
    null
  );
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const abortRef = useRef<AbortController | null>(null);
  const statusMapRef = useRef<Record<string, NodeRuntimeStatus>>({});

  const handleInputChange = useCallback(
    (payload: Record<string, unknown>, err: string | null) => {
      setInputPayload(payload);
      setInputErr(err);
    },
    []
  );

  const resetRunView = () => {
    setRunId(null);
    setRunStatus("idle");
    setCompletedNodes([]);
    setStreamTokens("");
    setPendingApproval(null);
    setApprovalResolved(null);
    setFinalOutput(null);
    setErrorMsg(null);
    statusMapRef.current = {};
    onNodeStatusChange({});
  };

  const executeRun = async (publishFirst: boolean) => {
    if (!workflow || running) return;
    if (inputErr) {
      toast.error("启动参数未完善", inputErr);
      return;
    }

    if (publishFirst) {
      const ok = await onSaveAndPublish();
      if (!ok) return;
    }

    resetRunView();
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
              setCompletedNodes((prev) => (prev.includes(nid) ? prev : [...prev, nid]));
              statusMapRef.current = {
                ...statusMapRef.current,
                [nid]: "completed",
              };
              onNodeStatusChange({ ...statusMapRef.current });
            }
          } else if (evt.event === "token") {
            const delta = String(evt.data.delta || "");
            if (delta) setStreamTokens((prev) => prev + delta);
          } else if (evt.event === "approval_required") {
            const payload = (evt.data.pending_approval || evt.data) as PendingApprovalPayload;
            setPendingApproval(payload);
            setRunStatus("waiting_approval");
            if (payload.node_id) {
              statusMapRef.current = {
                ...statusMapRef.current,
                [payload.node_id]: "waiting_approval",
              };
              onNodeStatusChange({ ...statusMapRef.current });
            }
          } else if (evt.event === "done") {
            const st = String(evt.data.status || "completed");
            setRunStatus(st === "rejected" ? "rejected" : "completed");
            setFinalOutput((evt.data.output as Record<string, unknown>) || {});
          } else if (evt.event === "error") {
            setRunStatus("failed");
            setErrorMsg(String(evt.data.message || "流程执行失败"));
          }
        },
        controller.signal
      );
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

  const handleInlineApprove = async (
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

      const traces = (updated.node_traces as { node_id?: string; status?: string }[]) || [];
      const nextMap: Record<string, NodeRuntimeStatus> = { ...statusMapRef.current };
      const doneIds = new Set(completedNodes);
      traces.forEach((t) => {
        if (t.node_id) {
          doneIds.add(t.node_id);
          nextMap[t.node_id] = t.status === "failed" ? "error" : "completed";
        }
      });
      statusMapRef.current = nextMap;
      onNodeStatusChange(nextMap);
      setCompletedNodes(Array.from(doneIds));

      const st = String(updated.status || "completed");
      if (st === "waiting_approval" && updated.pending_approval) {
        setPendingApproval(updated.pending_approval as PendingApprovalPayload);
        setApprovalResolved(null);
        setRunStatus("waiting_approval");
      } else {
        setRunStatus(st === "rejected" ? "rejected" : "completed");
        setFinalOutput((updated.output_data as Record<string, unknown>) || {});
      }
      toast.success(decision === "approve" ? "审批已通过并恢复执行" : "审批已驳回");
    } catch (err) {
      toast.error("审批恢复失败", err instanceof ApiError ? err.message : String(err));
    } finally {
      setResuming(false);
    }
  };

  const needsPublish = isDirty || workflow?.status !== "published";

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent size="sheet">
        <DialogHeader>
          <DialogTitle>画布调试试运行：{workflow?.name}</DialogTitle>
          <DialogDescription>
            实时流式运行并同步在左侧画布上逐节点点亮状态。
          </DialogDescription>
        </DialogHeader>

        <DialogBody className="space-y-4">
          {needsPublish && (
            <div className="rounded-lg border border-amber-500/40 bg-amber-500/10 p-3 text-xs flex items-start gap-2">
              <AlertTriangle className="h-4 w-4 text-amber-500 shrink-0 mt-0.5" />
              <div className="space-y-1">
                <div className="font-medium text-amber-700 dark:text-amber-300">
                  {workflow?.status !== "published"
                    ? "当前流程尚未发布冻结版本"
                    : "画布草稿有未发布的修改"}
                </div>
                <div className="text-muted-foreground">
                  运行时基于已发布版本执行；
                  {isAdmin ? "点击下方「保存并发布后运行」可立即生效。" : "请联系管理员先发布流程。"}
                </div>
              </div>
            </div>
          )}

          <WorkflowInputForm
            graph={currentGraph}
            objectTypes={objectTypes}
            disabled={running}
            onChange={handleInputChange}
          />

          <div className="flex items-center gap-2 flex-wrap pt-1">
            {running ? (
              <Button
                size="sm"
                variant="destructive"
                onClick={() => abortRef.current?.abort()}
              >
                <Square className="h-3.5 w-3.5" />
                停止流式运行
              </Button>
            ) : (
              <>
                {needsPublish && isAdmin ? (
                  <Button size="sm" onClick={() => executeRun(true)}>
                    <Play className="h-3.5 w-3.5" />
                    保存并发布后运行
                  </Button>
                ) : null}
                {workflow?.status === "published" && (
                  <Button
                    size="sm"
                    variant={needsPublish && isAdmin ? "outline" : "default"}
                    onClick={() => executeRun(false)}
                  >
                    <Play className="h-3.5 w-3.5" />
                    {needsPublish ? "用上次发布版本运行" : "开始调试运行"}
                  </Button>
                )}
              </>
            )}
            {runStatus !== "idle" && !running && (
              <Button size="sm" variant="ghost" onClick={resetRunView}>
                <RotateCcw className="h-3.5 w-3.5" />
                重置画布高亮
              </Button>
            )}
          </div>

          {runStatus !== "idle" && (
            <div className="rounded-xl border border-border bg-muted/25 p-3.5 space-y-2.5 text-xs">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-1.5 font-medium">
                  {runStatus === "running" && (
                    <Loader2 className="h-3.5 w-3.5 animate-spin text-primary" />
                  )}
                  {runStatus === "completed" && (
                    <CheckCircle2 className="h-3.5 w-3.5 text-emerald-500" />
                  )}
                  {(runStatus === "failed" || runStatus === "rejected") && (
                    <XCircle className="h-3.5 w-3.5 text-rose-500" />
                  )}
                  <span>运行状态：{runStatus}</span>
                </div>
                {runId && (
                  <span className="font-mono text-[10px] text-muted-foreground">
                    run:{runId.slice(0, 10)}
                  </span>
                )}
              </div>

              {completedNodes.length > 0 && (
                <div className="flex items-center gap-1.5 flex-wrap">
                  <span className="text-[11px] text-muted-foreground">已执行节点：</span>
                  {completedNodes.map((nid) => (
                    <Badge key={nid} variant="success" className="font-mono text-[10px]">
                      {nid}
                    </Badge>
                  ))}
                </div>
              )}
            </div>
          )}

          {streamTokens && (
            <div className="space-y-1.5">
              <Label>实时模型流式输出</Label>
              <div className="rounded-xl border border-border bg-card p-3.5 max-h-60 overflow-y-auto markdown-body">
                <ReactMarkdown remarkPlugins={[remarkGfm]}>{streamTokens}</ReactMarkdown>
              </div>
            </div>
          )}

          {pendingApproval && (
            <ApprovalInlineCard
              approval={pendingApproval}
              resolved={approvalResolved}
              submitting={resuming}
              onSubmit={handleInlineApprove}
            />
          )}

          {finalOutput && (
            <div className="space-y-1.5">
              <Label>最终流程输出 (output)</Label>
              <pre className="rounded-xl border border-emerald-500/30 bg-emerald-500/5 p-3 font-mono text-[11px] overflow-x-auto max-h-64 whitespace-pre-wrap break-all">
                {JSON.stringify(finalOutput, null, 2)}
              </pre>
            </div>
          )}

          {errorMsg && (
            <div className="rounded-lg border border-rose-500/35 bg-rose-500/10 p-3 text-xs text-rose-600 dark:text-rose-300">
              执行异常：{errorMsg}
            </div>
          )}
        </DialogBody>
      </DialogContent>
    </Dialog>
  );
}
