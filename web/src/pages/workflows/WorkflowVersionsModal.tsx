import { History, Loader2, RotateCcw } from "lucide-react";
import { useEffect, useState } from "react";
import { ApiError } from "@/api/client";
import { workflowApi } from "@/api/workflow";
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
import { formatDateTime } from "@/lib/utils";
import { toast } from "@/stores/toastStore";
import type { WorkflowGraph, WorkflowOut, WorkflowVersionOut } from "@/types/workflow";

interface WorkflowVersionsModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  workflow: WorkflowOut | null;
  isAdmin: boolean;
  onRestoreGraph: (graph: WorkflowGraph, versionNo: number) => void;
}

export function WorkflowVersionsModal({
  open,
  onOpenChange,
  workflow,
  isAdmin,
  onRestoreGraph,
}: WorkflowVersionsModalProps) {
  const [versions, setVersions] = useState<WorkflowVersionOut[]>([]);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (!open || !workflow) return;
    setLoading(true);
    workflowApi
      .listVersions(workflow.id)
      .then(setVersions)
      .catch((err) =>
        toast.error("加载版本历史失败", err instanceof ApiError ? err.message : String(err))
      )
      .finally(() => setLoading(false));
  }, [open, workflow]);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent size="md">
        <DialogHeader>
          <DialogTitle>冻结发布版本历史：{workflow?.name}</DialogTitle>
          <DialogDescription>
            每次发布均固化一份不可变快照，保障挂起中的人工审批实例按原版本精准恢复。
          </DialogDescription>
        </DialogHeader>
        <DialogBody>
          {loading ? (
            <div className="flex items-center justify-center py-10 gap-2 text-xs text-muted-foreground">
              <Loader2 className="h-4 w-4 animate-spin" />
              加载版本列表中...
            </div>
          ) : versions.length === 0 ? (
            <div className="py-10 text-center text-xs text-muted-foreground space-y-1.5">
              <History className="h-6 w-6 mx-auto opacity-35" />
              <div>尚无已发布版本，请先点击「发布版本」</div>
            </div>
          ) : (
            <div className="space-y-2.5">
              {versions.map((v) => {
                const isActive = v.id === workflow?.published_version_id;
                return (
                  <div
                    key={v.id}
                    className="rounded-xl border border-border bg-card p-3.5 flex items-start justify-between gap-3"
                  >
                    <div className="space-y-1 min-w-0">
                      <div className="flex items-center gap-2">
                        <Badge variant={isActive ? "success" : "secondary"} className="font-mono">
                          v{v.version_no}
                        </Badge>
                        {isActive && <Badge variant="default">当前线上版本</Badge>}
                        <span className="text-[11px] text-muted-foreground font-mono">
                          {v.graph_json?.nodes?.length || 0} 节点 ·{" "}
                          {v.graph_json?.edges?.length || 0} 连线
                        </span>
                      </div>
                      <p className="text-xs text-foreground">
                        {v.changelog || "无变更说明"}
                      </p>
                      <div className="text-[10px] font-mono text-muted-foreground">
                        发布于 {formatDateTime(v.created_at)}
                      </div>
                    </div>
                    {isAdmin && (
                      <Button
                        size="xs"
                        variant="outline"
                        onClick={() => {
                          onRestoreGraph(v.graph_json, v.version_no);
                          onOpenChange(false);
                        }}
                      >
                        <RotateCcw className="h-3 w-3" />
                        载入草稿
                      </Button>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </DialogBody>
      </DialogContent>
    </Dialog>
  );
}
