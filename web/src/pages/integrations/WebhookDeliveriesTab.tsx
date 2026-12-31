import {
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Eye,
  Loader2,
  RefreshCw,
  ScrollText,
  XCircle,
} from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { ApiError } from "@/api/client";
import { integrationApi } from "@/api/integration";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { EmptyState } from "@/components/ui/empty-state";
import { Label } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { formatDateTime } from "@/lib/utils";
import { toast } from "@/stores/toastStore";
import type {
  DeliveryStatus,
  WebhookDeliveryOut,
  WebhookTriggerOut,
} from "@/types/integration";

interface WebhookDeliveriesTabProps {
  triggers: WebhookTriggerOut[];
  refreshToken: number;
}

export function WebhookDeliveriesTab({
  triggers,
  refreshToken,
}: WebhookDeliveriesTabProps) {
  const [triggerCode, setTriggerCode] = useState("");
  const [statusFilter, setStatusFilter] = useState<"" | DeliveryStatus>("");
  const [page, setPage] = useState(1);
  const [total, setTotal] = useState(0);
  const [items, setItems] = useState<WebhookDeliveryOut[]>([]);
  const [loading, setLoading] = useState(false);
  const [inspectItem, setInspectItem] = useState<WebhookDeliveryOut | null>(null);

  const loadList = useCallback(async () => {
    setLoading(true);
    try {
      const res = await integrationApi.listWebhookDeliveries({
        trigger_code: triggerCode || undefined,
        status: statusFilter || undefined,
        page,
        page_size: 15,
      });
      setItems(res.items);
      setTotal(res.total);
    } catch (err) {
      toast.error("加载调用日志失败", err instanceof ApiError ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, [triggerCode, statusFilter, page]);

  useEffect(() => {
    loadList();
  }, [loadList, refreshToken]);

  const totalPages = Math.max(1, Math.ceil(total / 15));

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between gap-3 flex-wrap">
        <div className="flex items-center gap-2 flex-wrap">
          <SelectField
            value={triggerCode}
            onValueChange={(v) => {
              setTriggerCode(v);
              setPage(1);
            }}
            className="h-8 w-52 text-xs font-mono"
            options={[
              { value: "", label: "全部触发器编码" },
              ...triggers.map((t) => ({
                value: t.code,
                label: `${t.name} (${t.code})`,
              })),
            ]}
          />

          <SelectField
            value={statusFilter}
            onValueChange={(v) => {
              setStatusFilter(v as "" | DeliveryStatus);
              setPage(1);
            }}
            className="h-8 w-36 text-xs"
            options={[
              { value: "", label: "全部状态" },
              { value: "success", label: "成功 (success)" },
              { value: "failed", label: "失败 (failed)" },
            ]}
          />

          <Button size="sm" variant="outline" onClick={loadList} disabled={loading}>
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
            刷新
          </Button>
        </div>
        <span className="text-xs text-muted-foreground">共 {total} 条调用日志</span>
      </div>

      <Card className="overflow-hidden">
        {loading ? (
          <div className="flex items-center justify-center py-16 gap-2 text-xs text-muted-foreground">
            <Loader2 className="h-4 w-4 animate-spin" />
            加载调用日志...
          </div>
        ) : items.length === 0 ? (
          <EmptyState
            icon={<ScrollText className="h-6 w-6" />}
            title="暂无 Webhook 调用日志"
            description="在「Webhook 触发器」中点击「模拟外部推送」后，成功与失败的同步详情均会自动记录在此。"
          />
        ) : (
          <>
            <div className="overflow-x-auto">
              <table className="w-full text-xs">
                <thead>
                  <tr className="border-b border-border bg-muted/40 text-left text-muted-foreground">
                    <th className="px-4 py-2.5 font-medium">触发器编码</th>
                    <th className="px-4 py-2.5 font-medium">状态</th>
                    <th className="px-4 py-2.5 font-medium">耗时</th>
                    <th className="px-4 py-2.5 font-medium">结果 / 错误摘要</th>
                    <th className="px-4 py-2.5 font-medium">调用时间</th>
                    <th className="px-4 py-2.5 font-medium text-right">详情</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border/60">
                  {items.map((item) => (
                    <tr
                      key={item.id}
                      onClick={() => setInspectItem(item)}
                      className="cursor-pointer hover:bg-muted/30 transition-colors"
                    >
                      <td className="px-4 py-3 font-mono font-medium">
                        {item.trigger_code}
                      </td>
                      <td className="px-4 py-3">
                        <Badge
                          variant={item.status === "success" ? "success" : "destructive"}
                          className="gap-1"
                        >
                          {item.status === "success" ? (
                            <CheckCircle2 className="h-2.5 w-2.5" />
                          ) : (
                            <XCircle className="h-2.5 w-2.5" />
                          )}
                          {item.status}
                        </Badge>
                      </td>
                      <td className="px-4 py-3 font-mono text-muted-foreground">
                        {item.duration_ms} ms
                      </td>
                      <td className="px-4 py-3 max-w-sm truncate text-muted-foreground">
                        {item.status === "failed"
                          ? item.error_message || "执行失败"
                          : item.mapped_result
                            ? `external_id=${String(item.mapped_result.external_id || "")} · created=${String(item.mapped_result.created ?? "")}`
                            : "同步成功"}
                      </td>
                      <td className="px-4 py-3 font-mono text-[11px] text-muted-foreground whitespace-nowrap">
                        {formatDateTime(item.created_at)}
                      </td>
                      <td className="px-4 py-3 text-right">
                        <Button size="xs" variant="outline">
                          <Eye className="h-3 w-3" />
                          排查
                        </Button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            {totalPages > 1 && (
              <div className="flex items-center justify-between border-t border-border px-4 py-2 text-xs text-muted-foreground">
                <span>
                  第 {page} / {totalPages} 页
                </span>
                <div className="flex items-center gap-1.5">
                  <Button
                    size="xs"
                    variant="outline"
                    disabled={page <= 1}
                    onClick={() => setPage((p) => p - 1)}
                  >
                    <ChevronLeft className="h-3.5 w-3.5" />
                  </Button>
                  <Button
                    size="xs"
                    variant="outline"
                    disabled={page >= totalPages}
                    onClick={() => setPage((p) => p + 1)}
                  >
                    <ChevronRight className="h-3.5 w-3.5" />
                  </Button>
                </div>
              </div>
            )}
          </>
        )}
      </Card>

      {/* 调用详情排查抽屉 */}
      <Dialog open={Boolean(inspectItem)} onOpenChange={(o) => !o && setInspectItem(null)}>
        <DialogContent size="sheet">
          {inspectItem && (
            <>
              <DialogHeader>
                <div className="flex items-center gap-2">
                  <Badge
                    variant={inspectItem.status === "success" ? "success" : "destructive"}
                  >
                    {inspectItem.status}
                  </Badge>
                  <DialogTitle className="font-mono text-sm">
                    {inspectItem.trigger_code}
                  </DialogTitle>
                </div>
                <DialogDescription className="font-mono text-[11px]">
                  Delivery ID: {inspectItem.id} · 耗时 {inspectItem.duration_ms}ms ·{" "}
                  {formatDateTime(inspectItem.created_at)}
                </DialogDescription>
              </DialogHeader>
              <DialogBody className="space-y-4">
                {inspectItem.error_message && (
                  <div className="rounded-lg border border-rose-500/35 bg-rose-500/10 p-3 text-xs text-rose-600 dark:text-rose-300">
                    <div className="font-semibold mb-1">失败原因 (error_message)</div>
                    <div className="break-words">{inspectItem.error_message}</div>
                  </div>
                )}

                <div className="space-y-1.5">
                  <Label>外部入站原始报文 (request_payload)</Label>
                  <pre className="rounded-lg border border-border bg-muted/50 p-3 font-mono text-[11px] overflow-x-auto max-h-60">
                    {JSON.stringify(inspectItem.request_payload, null, 2)}
                  </pre>
                </div>

                {inspectItem.mapped_result && (
                  <div className="space-y-1.5">
                    <Label>本体映射与执行结果 (mapped_result)</Label>
                    <pre className="rounded-lg border border-emerald-500/30 bg-emerald-500/5 p-3 font-mono text-[11px] overflow-x-auto max-h-60">
                      {JSON.stringify(inspectItem.mapped_result, null, 2)}
                    </pre>
                  </div>
                )}
              </DialogBody>
            </>
          )}
        </DialogContent>
      </Dialog>
    </div>
  );
}
