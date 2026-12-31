import {
  CheckCircle2,
  Clock,
  Loader2,
  Play,
  RefreshCw,
  ShieldAlert,
  Workflow,
  XCircle,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { agentApi } from "@/api/agent";
import { ApiError } from "@/api/client";
import { workflowApi } from "@/api/workflow";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { EmptyState } from "@/components/ui/empty-state";
import { Label, Textarea } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { formatDateTime } from "@/lib/utils";
import { toast } from "@/stores/toastStore";
import type { PendingApprovalPayload } from "@/types/chat";
import type { WorkflowOut, WorkflowRunOut, WorkflowRunStatus } from "@/types/workflow";
import { ApprovalInlineCard } from "./ApprovalInlineCard";

const STATUS_BADGE: Record<
  WorkflowRunStatus,
  { label: string; variant: "warning" | "success" | "destructive" | "info" | "secondary" }
> = {
  waiting_approval: { label: "待人工审批", variant: "warning" },
  running: { label: "运行中", variant: "info" },
  completed: { label: "已完成", variant: "success" },
  rejected: { label: "已拒绝", variant: "destructive" },
  failed: { label: "执行失败", variant: "destructive" },
};

interface WorkflowApprovalsPaneProps {
  onPendingCountChange?: (count: number) => void;
}

export function WorkflowApprovalsPane({
  onPendingCountChange,
}: WorkflowApprovalsPaneProps) {
  const [filterStatus, setFilterStatus] = useState<"waiting_approval" | "all">(
    "waiting_approval"
  );
  const [runs, setRuns] = useState<WorkflowRunOut[]>([]);
  const [workflows, setWorkflows] = useState<WorkflowOut[]>([]);
  const [loading, setLoading] = useState(true);
  const [submittingRunId, setSubmittingRunId] = useState<string | null>(null);

  // 快速触发已发布流程的弹窗（便于 F1 阶段直接体验审批队列）
  const [triggerOpen, setTriggerOpen] = useState(false);
  const [triggerWfId, setTriggerWfId] = useState("");
  const [triggerJson, setTriggerJson] = useState(
    JSON.stringify(
      {
        house_id: "",
        new_price: 189,
        reason: "业主急售申请调整挂牌价",
      },
      null,
      2
    )
  );
  const [triggering, setTriggering] = useState(false);

  const wfMap = useMemo(
    () => new Map(workflows.map((w) => [w.id, w])),
    [workflows]
  );

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const [wfs, pendingRes, currentRes] = await Promise.all([
        workflowApi.listWorkflows(),
        workflowApi.listRuns({ status: "waiting_approval", page: 1, page_size: 1 }),
        workflowApi.listRuns({
          status: filterStatus === "waiting_approval" ? "waiting_approval" : undefined,
          page: 1,
          page_size: 30,
        }),
      ]);
      setWorkflows(wfs);
      setRuns(currentRes.items);
      onPendingCountChange?.(pendingRes.total);
    } catch (err) {
      toast.error("加载审批队列失败", err instanceof ApiError ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, [filterStatus, onPendingCountChange]);

  useEffect(() => {
    loadData();
  }, [loadData]);

  const handleResumeRun = async (
    runId: string,
    decision: "approve" | "reject",
    editedParams: Record<string, unknown> | null,
    comment: string
  ) => {
    setSubmittingRunId(runId);
    try {
      await agentApi.resumeWorkflowRun(runId, {
        decision,
        edited_params: editedParams,
        comment: comment || null,
      });
      toast.success(
        decision === "approve" ? "流程审批已通过" : "流程审批已驳回",
        `运行实例 ${runId.slice(0, 8)} 已恢复执行`
      );
      await loadData();
    } catch (err) {
      toast.error("提交审批失败", err instanceof ApiError ? err.message : String(err));
    } finally {
      setSubmittingRunId(null);
    }
  };

  const publishedWfs = workflows.filter((w) => w.status === "published");

  const handleTriggerWorkflow = async () => {
    if (!triggerWfId) {
      toast.error("请选择一个已发布流程");
      return;
    }
    let parsed: Record<string, unknown>;
    try {
      parsed = JSON.parse(triggerJson);
    } catch {
      toast.error("流程入参 JSON 格式错误");
      return;
    }
    setTriggering(true);
    try {
      const out = await agentApi.runWorkflow(triggerWfId, parsed);
      const status = String(out?.status || "");
      toast.success(
        "流程已触发",
        status === "waiting_approval"
          ? "流程已挂起并进入下方待审批队列"
          : `当前状态：${status || "已提交"}`
      );
      setTriggerOpen(false);
      await loadData();
    } catch (err) {
      toast.error("触发流程失败", err instanceof ApiError ? err.message : String(err));
    } finally {
      setTriggering(false);
    }
  };

  return (
    <div className="h-full overflow-y-auto p-5 space-y-4">
      <div className="flex items-center justify-between gap-3 flex-wrap">
        <div className="flex items-center gap-2">
          <Button
            size="sm"
            variant={filterStatus === "waiting_approval" ? "default" : "outline"}
            onClick={() => setFilterStatus("waiting_approval")}
          >
            <ShieldAlert className="h-3.5 w-3.5" />
            待审批队列
          </Button>
          <Button
            size="sm"
            variant={filterStatus === "all" ? "default" : "outline"}
            onClick={() => setFilterStatus("all")}
          >
            <Clock className="h-3.5 w-3.5" />
            全部运行记录
          </Button>
        </div>

        <div className="flex items-center gap-2">
          {publishedWfs.length > 0 && (
            <Button
              size="sm"
              variant="outline"
              onClick={() => {
                setTriggerWfId(publishedWfs[0].id);
                setTriggerOpen(true);
              }}
            >
              <Play className="h-3.5 w-3.5" />
              触发已发布流程
            </Button>
          )}
          <Button size="sm" variant="outline" onClick={loadData} disabled={loading}>
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
            刷新
          </Button>
        </div>
      </div>

      {loading ? (
        <div className="flex items-center justify-center py-20 gap-2 text-xs text-muted-foreground">
          <Loader2 className="h-4 w-4 animate-spin" />
          加载流程运行记录...
        </div>
      ) : runs.length === 0 ? (
        <Card>
          <EmptyState
            icon={<CheckCircle2 className="h-6 w-6" />}
            title={
              filterStatus === "waiting_approval"
                ? "当前没有待人工审批的流程任务"
                : "暂无编排流程运行记录"
            }
            description="当事件触发或手动触发包含审批节点的编排流程时，挂起任务将实时出现在此处。"
          />
        </Card>
      ) : (
        <div className="space-y-4">
          {runs.map((run) => {
            const wf = wfMap.get(run.workflow_id);
            const badge = STATUS_BADGE[run.status] || {
              label: run.status,
              variant: "secondary" as const,
            };
            return (
              <Card key={run.id} className="p-4 space-y-3.5">
                <div className="flex items-start justify-between gap-3 flex-wrap">
                  <div className="space-y-1">
                    <div className="flex items-center gap-2 flex-wrap">
                      <Workflow className="h-4 w-4 text-primary" />
                      <span className="text-sm font-semibold">
                        {wf?.name || "编排流程"}
                      </span>
                      {wf?.code && (
                        <Badge variant="outline" className="font-mono text-[10px]">
                          {wf.code}
                        </Badge>
                      )}
                      <Badge variant={badge.variant}>{badge.label}</Badge>
                      <Badge variant="secondary" className="text-[10px]">
                        触发方式：{run.trigger_type}
                      </Badge>
                    </div>
                    <div className="font-mono text-[11px] text-muted-foreground">
                      Run ID: {run.id} · 开始于 {formatDateTime(run.started_at)}
                    </div>
                  </div>
                </div>

                {/* 节点执行轨迹 */}
                {run.node_traces && run.node_traces.length > 0 && (
                  <div className="flex items-center gap-1.5 flex-wrap">
                    <span className="text-[11px] text-muted-foreground mr-1">
                      节点轨迹:
                    </span>
                    {run.node_traces.map((tr, i) => (
                      <Badge
                        key={i}
                        variant={
                          tr.status === "completed"
                            ? "success"
                            : tr.status === "rejected" || tr.status === "failed"
                              ? "destructive"
                              : "outline"
                        }
                        className="font-mono text-[10px]"
                      >
                        {String(tr.node_name || tr.node_id || `step_${i}`)}
                        {tr.summary ? ` (${String(tr.summary)})` : ""}
                      </Badge>
                    ))}
                  </div>
                )}

                {/* 待审批交互卡片 */}
                {run.status === "waiting_approval" && run.pending_approval && (
                  <ApprovalInlineCard
                    approval={run.pending_approval as PendingApprovalPayload}
                    submitting={submittingRunId === run.id}
                    onSubmit={(decision, editedParams, comment) =>
                      handleResumeRun(run.id, decision, editedParams, comment)
                    }
                  />
                )}

                {/* 已完成 / 报错输出预览 */}
                {run.output_data && run.status !== "waiting_approval" && (
                  <details className="rounded-lg border border-border bg-muted/30 p-2.5 text-xs">
                    <summary className="cursor-pointer font-medium text-muted-foreground">
                      查看流程输入 / 输出详情
                    </summary>
                    <pre className="mt-2 font-mono text-[11px] overflow-x-auto max-h-48">
                      {JSON.stringify(
                        { input_data: run.input_data, output_data: run.output_data },
                        null,
                        2
                      )}
                    </pre>
                  </details>
                )}

                {run.error_message && (
                  <div className="flex items-center gap-1.5 rounded-lg border border-rose-500/35 bg-rose-500/10 px-3 py-2 text-xs text-rose-600 dark:text-rose-300">
                    <XCircle className="h-3.5 w-3.5 shrink-0" />
                    <span>{run.error_message}</span>
                  </div>
                )}
              </Card>
            );
          })}
        </div>
      )}

      {/* 快速触发已发布流程弹窗 */}
      <Dialog open={triggerOpen} onOpenChange={setTriggerOpen}>
        <DialogContent size="md">
          <DialogHeader>
            <DialogTitle>手动触发已发布流程</DialogTitle>
            <DialogDescription>
              调用 <code className="font-mono">POST /agent-api/workflows/{"{id}"}/run</code>，若流程包含审批节点将自动挂起并进入待审批队列。
            </DialogDescription>
          </DialogHeader>
          <DialogBody className="space-y-3.5">
            <div className="space-y-1.5">
              <Label>选择已发布流程</Label>
              <SelectField
                value={triggerWfId}
                onValueChange={setTriggerWfId}
                placeholder="请选择已发布流程"
                options={publishedWfs.map((wf) => ({
                  value: wf.id,
                  label: `${wf.name} (${wf.code})`,
                }))}
              />
            </div>
            <div className="space-y-1.5">
              <Label>启动参数 input_data (JSON)</Label>
              <Textarea
                value={triggerJson}
                onChange={(e) => setTriggerJson(e.target.value)}
                className="font-mono text-xs min-h-[140px]"
              />
              <p className="text-[11px] text-muted-foreground">
                提示：可到「数据与图谱」复制一套房源的 UUID 填入{" "}
                <code className="font-mono">house_id</code>。
              </p>
            </div>
          </DialogBody>
          <DialogFooter>
            <Button variant="outline" size="sm" onClick={() => setTriggerOpen(false)}>
              取消
            </Button>
            <Button size="sm" onClick={handleTriggerWorkflow} disabled={triggering}>
              {triggering ? (
                <>
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  运行中...
                </>
              ) : (
                <>
                  <Play className="h-3.5 w-3.5" />
                  立即运行
                </>
              )}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
