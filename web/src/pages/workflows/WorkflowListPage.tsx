import {
  CheckCircle2,
  Clock,
  Edit3,
  History,
  Layers,
  Loader2,
  Play,
  Plus,
  RefreshCw,
  Search,
  ShieldAlert,
  Sparkles,
  Trash2,
  Workflow,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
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
import { Input, Label, Textarea } from "@/components/ui/input";
import { cn, formatShortTime } from "@/lib/utils";
import { useAuthStore } from "@/stores/authStore";
import { confirm } from "@/stores/confirmStore";
import { toast } from "@/stores/toastStore";
import type { WorkflowOut, WorkflowStatus } from "@/types/workflow";
import { WORKFLOW_TEMPLATES } from "./workflowTemplates";

export function WorkflowListPage() {
  const { user } = useAuthStore();
  const isAdmin = user?.role === "admin";
  const navigate = useNavigate();

  const [workflows, setWorkflows] = useState<WorkflowOut[]>([]);
  const [pendingApprovals, setPendingApprovals] = useState(0);
  const [loading, setLoading] = useState(true);

  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState<"all" | WorkflowStatus>("all");

  // 新建流程弹窗
  const [createOpen, setCreateOpen] = useState(false);
  const [newTplId, setNewTplId] = useState("semantic_qa");
  const [newCode, setNewCode] = useState("");
  const [newName, setNewName] = useState("");
  const [newDesc, setNewDesc] = useState("");
  const [creating, setCreating] = useState(false);

  const loadList = useCallback(async () => {
    setLoading(true);
    try {
      const [wfs, pendingRes] = await Promise.all([
        workflowApi.listWorkflows(),
        workflowApi.listRuns({ status: "waiting_approval", page: 1, page_size: 1 }),
      ]);
      setWorkflows(wfs);
      setPendingApprovals(pendingRes.total);
    } catch (err) {
      toast.error("加载流程列表失败", err instanceof ApiError ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadList();
  }, [loadList]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return workflows.filter((w) => {
      if (statusFilter !== "all" && w.status !== statusFilter) return false;
      if (!q) return true;
      return (
        w.name.toLowerCase().includes(q) ||
        w.code.toLowerCase().includes(q) ||
        (w.description || "").toLowerCase().includes(q)
      );
    });
  }, [workflows, search, statusFilter]);

  const stats = useMemo(() => {
    const published = workflows.filter((w) => w.status === "published").length;
    const draft = workflows.filter((w) => w.status === "draft").length;
    return { total: workflows.length, published, draft };
  }, [workflows]);

  const openCreateDialog = () => {
    const tpl = WORKFLOW_TEMPLATES.find((t) => t.id === "semantic_qa")!;
    setNewTplId(tpl.id);
    setNewCode(`${tpl.suggestedCode}_${Math.floor(Math.random() * 90 + 10)}`);
    setNewName(tpl.name);
    setNewDesc(tpl.description);
    setCreateOpen(true);
  };

  const handleCreate = async () => {
    if (!newCode.trim() || !newName.trim()) {
      toast.error("请填写流程编码与名称");
      return;
    }
    const tpl =
      WORKFLOW_TEMPLATES.find((t) => t.id === newTplId) || WORKFLOW_TEMPLATES[0];
    setCreating(true);
    try {
      const created = await workflowApi.createWorkflow({
        code: newCode.trim(),
        name: newName.trim(),
        description: newDesc.trim() || null,
        draft_graph: tpl.graph,
      });
      toast.success("新流程已创建", "正在打开可视化画布编辑器...");
      setCreateOpen(false);
      navigate(`/workflows/${created.id}/edit`);
    } catch (err) {
      toast.error("创建流程失败", err instanceof ApiError ? err.message : String(err));
    } finally {
      setCreating(false);
    }
  };

  const handleDelete = async (wf: WorkflowOut) => {
    const ok = await confirm({
      title: `删除流程「${wf.name}」`,
      description: `确认删除编排流程 ${wf.code} 吗？其历史草稿与绑定的事件触发器将一并清理。`,
      confirmText: "确认删除",
      variant: "destructive",
    });
    if (!ok) return;
    try {
      await workflowApi.deleteWorkflow(wf.id);
      toast.success("已删除流程", wf.name);
      await loadList();
    } catch (err) {
      toast.error("删除失败", err instanceof ApiError ? err.message : String(err));
    }
  };

  return (
    <div className="h-full overflow-y-auto p-5 space-y-5">
      {/* 顶部概览指标卡 */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3.5">
        <Card className="p-4 flex items-center justify-between">
          <div>
            <div className="text-[11px] text-muted-foreground">全部编排流程</div>
            <div className="text-xl font-bold mt-1 font-mono">{stats.total}</div>
          </div>
          <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-primary/10 text-primary">
            <Workflow className="h-4 w-4" />
          </div>
        </Card>
        <Card className="p-4 flex items-center justify-between">
          <div>
            <div className="text-[11px] text-muted-foreground">已发布（可直接运行）</div>
            <div className="text-xl font-bold mt-1 font-mono text-emerald-600 dark:text-emerald-400">
              {stats.published}
            </div>
          </div>
          <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-emerald-500/12 text-emerald-600 dark:text-emerald-400">
            <CheckCircle2 className="h-4 w-4" />
          </div>
        </Card>
        <Card className="p-4 flex items-center justify-between">
          <div>
            <div className="text-[11px] text-muted-foreground">编排草稿中</div>
            <div className="text-xl font-bold mt-1 font-mono text-muted-foreground">
              {stats.draft}
            </div>
          </div>
          <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-muted text-muted-foreground">
            <Clock className="h-4 w-4" />
          </div>
        </Card>
        <Card
          onClick={() => navigate("/chat")}
          className="p-4 flex items-center justify-between cursor-pointer hover:border-amber-500/50 transition-colors"
        >
          <div>
            <div className="text-[11px] text-muted-foreground">待人工审批任务</div>
            <div className="text-xl font-bold mt-1 font-mono text-amber-600 dark:text-amber-400">
              {pendingApprovals}
            </div>
          </div>
          <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-amber-500/12 text-amber-600 dark:text-amber-400">
            <ShieldAlert className="h-4 w-4" />
          </div>
        </Card>
      </div>

      {/* 筛选与新建操作条 */}
      <div className="flex items-center justify-between gap-3 flex-wrap">
        <div className="flex items-center gap-2 flex-wrap flex-1 min-w-[260px]">
          <div className="relative flex-1 max-w-sm">
            <Search className="pointer-events-none absolute left-3 top-2.5 h-3.5 w-3.5 text-muted-foreground" />
            <Input
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="按流程名称、编码或描述搜索..."
              className="pl-8 h-9 text-xs"
            />
          </div>

          <div className="inline-flex rounded-lg bg-muted p-1 text-xs">
            {(
              [
                ["all", "全部"],
                ["published", "已发布"],
                ["draft", "草稿"],
              ] as const
            ).map(([val, label]) => (
              <button
                key={val}
                type="button"
                onClick={() => setStatusFilter(val)}
                className={cn(
                  "rounded-md px-2.5 py-1 text-xs font-medium transition-all",
                  statusFilter === val
                    ? "bg-card text-foreground shadow-sm"
                    : "text-muted-foreground hover:text-foreground"
                )}
              >
                {label}
              </button>
            ))}
          </div>
        </div>

        <div className="flex items-center gap-2">
          <Button size="sm" variant="outline" onClick={loadList} disabled={loading}>
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
            刷新
          </Button>
          {isAdmin && (
            <Button size="sm" onClick={openCreateDialog}>
              <Plus className="h-3.5 w-3.5" />
              新建流程
            </Button>
          )}
        </div>
      </div>

      {/* 流程卡片墙 */}
      {loading ? (
        <div className="flex items-center justify-center py-24 gap-2 text-xs text-muted-foreground">
          <Loader2 className="h-4 w-4 animate-spin" />
          加载编排流程列表中...
        </div>
      ) : filtered.length === 0 ? (
        <Card>
          <EmptyState
            icon={<Sparkles className="h-6 w-6" />}
            title={workflows.length === 0 ? "尚未创建任何编排流程" : "没有匹配的流程"}
            description={
              workflows.length === 0
                ? "点击右上角「新建流程」，可从 4 套行业场景模板快速搭建并发布你的智能业务流。"
                : "请调整搜索关键词或切换状态筛选条件。"
            }
            action={
              workflows.length === 0 && isAdmin ? (
                <Button size="sm" onClick={openCreateDialog}>
                  <Plus className="h-3.5 w-3.5" />
                  立即新建流程
                </Button>
              ) : undefined
            }
          />
        </Card>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
          {filtered.map((wf) => {
            const isPublished = wf.status === "published";
            const nodeCount = wf.draft_graph?.nodes?.length || 0;
            const edgeCount = wf.draft_graph?.edges?.length || 0;
            return (
              <Card
                key={wf.id}
                className="flex flex-col overflow-hidden hover:border-primary/45 hover:shadow-md transition-all"
              >
                <div className="p-4 flex-1 flex flex-col gap-2.5">
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <div className="flex items-center gap-2">
                        <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
                          <Workflow className="h-3.5 w-3.5" />
                        </div>
                        <h3 className="text-sm font-semibold truncate">{wf.name}</h3>
                      </div>
                      <div className="font-mono text-[11px] text-muted-foreground mt-1 truncate">
                        {wf.code}
                      </div>
                    </div>

                    <Badge variant={isPublished ? "success" : "secondary"} className="shrink-0">
                      {isPublished ? (
                        <>
                          <CheckCircle2 className="h-2.5 w-2.5" />
                          已发布
                        </>
                      ) : (
                        "草稿"
                      )}
                    </Badge>
                  </div>

                  <p className="text-xs text-muted-foreground leading-relaxed line-clamp-2 min-h-[36px]">
                    {wf.description || "暂无流程业务描述"}
                  </p>

                  <div className="mt-auto flex items-center justify-between pt-1 text-[11px] text-muted-foreground">
                    <span className="inline-flex items-center gap-1">
                      <Layers className="h-3 w-3" />
                      {nodeCount} 节点 · {edgeCount} 连线
                    </span>
                    <span className="font-mono">{formatShortTime(wf.updated_at)}</span>
                  </div>
                </div>

                {/* 底部直达操作栏：始终贴底对齐 */}
                <div className="mt-auto border-t border-border bg-muted/25 px-3.5 py-2.5 flex items-center gap-2">
                  <Button
                    size="xs"
                    className="flex-1"
                    disabled={!isPublished}
                    title={isPublished ? "进入独立运行页执行流程" : "请先在编排画布发布版本"}
                    onClick={() => navigate(`/workflows/${wf.id}/run`)}
                  >
                    <Play className="h-3 w-3" />
                    运行流程
                  </Button>
                  <Button
                    size="xs"
                    variant="outline"
                    className="flex-1"
                    onClick={() => navigate(`/workflows/${wf.id}/edit`)}
                  >
                    <Edit3 className="h-3 w-3" />
                    编排画布
                  </Button>
                  <Button
                    size="icon"
                    variant="outline"
                    className="h-7 w-7 shrink-0"
                    title="查看该流程运行历史"
                    onClick={() => navigate(`/workflows/${wf.id}/run?tab=history`)}
                  >
                    <History className="h-3.5 w-3.5" />
                  </Button>
                  {isAdmin && (
                    <Button
                      size="icon"
                      variant="ghost"
                      className="h-7 w-7 shrink-0 text-muted-foreground hover:text-destructive"
                      title="删除流程"
                      onClick={() => handleDelete(wf)}
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </Button>
                  )}
                </div>
              </Card>
            );
          })}
        </div>
      )}

      {/* 新建流程（4 套场景模板）弹窗 */}
      <Dialog open={createOpen} onOpenChange={setCreateOpen}>
        <DialogContent size="lg">
          <DialogHeader>
            <DialogTitle>新建编排流程 (Workflow)</DialogTitle>
            <DialogDescription>
              选择空白画布或预置场景模板创建，创建后将直接进入全屏可视化画布编排器。
            </DialogDescription>
          </DialogHeader>
          <DialogBody className="space-y-4">
            <div className="space-y-2">
              <Label>选择启动模板</Label>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                {WORKFLOW_TEMPLATES.map((tpl) => {
                  const active = newTplId === tpl.id;
                  return (
                    <button
                      key={tpl.id}
                      type="button"
                      onClick={() => {
                        setNewTplId(tpl.id);
                        setNewCode(`${tpl.suggestedCode}_${Math.floor(Math.random() * 90 + 10)}`);
                        setNewName(tpl.name);
                        setNewDesc(tpl.description);
                      }}
                      className={cn(
                        "rounded-xl border p-3 text-left transition-all",
                        active
                          ? "border-primary bg-primary/8 ring-1 ring-primary/40"
                          : "border-border bg-card hover:border-primary/40"
                      )}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-xs font-semibold">{tpl.name}</span>
                        <Badge variant="outline" className="text-[10px]">
                          {tpl.graph.nodes.length} 节点
                        </Badge>
                      </div>
                      <p className="text-[11px] text-muted-foreground mt-1 leading-relaxed line-clamp-2">
                        {tpl.description}
                      </p>
                    </button>
                  );
                })}
              </div>
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-1.5">
                <Label>流程编码 (code) *</Label>
                <Input
                  value={newCode}
                  onChange={(e) => setNewCode(e.target.value)}
                  placeholder="小写字母开头，如 house_advisor"
                  className="font-mono text-xs"
                />
              </div>
              <div className="space-y-1.5">
                <Label>流程名称 *</Label>
                <Input
                  value={newName}
                  onChange={(e) => setNewName(e.target.value)}
                  placeholder="例如：智能查房推荐流"
                  className="text-xs"
                />
              </div>
            </div>

            <div className="space-y-1.5">
              <Label>流程说明</Label>
              <Textarea
                value={newDesc}
                onChange={(e) => setNewDesc(e.target.value)}
                className="min-h-[64px] text-xs"
              />
            </div>
          </DialogBody>
          <DialogFooter>
            <Button variant="outline" size="sm" onClick={() => setCreateOpen(false)}>
              取消
            </Button>
            <Button size="sm" onClick={handleCreate} disabled={creating}>
              {creating ? "创建中..." : "创建并进入画布"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
