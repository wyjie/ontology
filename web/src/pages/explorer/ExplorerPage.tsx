import {
  ChevronLeft,
  ChevronRight,
  Database,
  Filter,
  Loader2,
  Network,
  Plus,
  RefreshCw,
  Search,
  Sparkles,
  Trash2,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { ApiError } from "@/api/client";
import { ontologyApi } from "@/api/ontology";
import { DynamicPropertyForm } from "@/components/ontology/DynamicPropertyForm";
import { InstanceSubgraph } from "@/components/ontology/InstanceSubgraph";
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
import { Input, Label } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import {
  CHECKERBOARD_BG_STYLE,
  extractPrimaryImageUrl,
  isImageUrlValue,
} from "@/lib/media";
import { cn, formatPropertyValue, formatShortTime, getTypeColor } from "@/lib/utils";
import { useAuthStore } from "@/stores/authStore";
import { confirm } from "@/stores/confirmStore";
import { toast } from "@/stores/toastStore";
import type {
  HybridSearchOut,
  LinkTypeOut,
  ObjectOut,
  ObjectTypeOut,
  PropertyFilter,
  PropertyFilterOp,
} from "@/types/ontology";
import { ObjectDetailDrawer } from "./ObjectDetailDrawer";

const FILTER_OPS: { value: PropertyFilterOp; label: string }[] = [
  { value: "eq", label: "等于 (=)" },
  { value: "ne", label: "不等于 (!=)" },
  { value: "lt", label: "小于 (<)" },
  { value: "lte", label: "小于等于 (<=)" },
  { value: "gt", label: "大于 (>)" },
  { value: "gte", label: "大于等于 (>=)" },
  { value: "contains", label: "包含 (contains)" },
  { value: "in", label: "属于列表 (in)" },
];

interface FilterDraft {
  field: string;
  op: PropertyFilterOp;
  rawValue: string;
}

export function ExplorerPage() {
  const { user } = useAuthStore();
  const isAdmin = user?.role === "admin";

  const [objectTypes, setObjectTypes] = useState<ObjectTypeOut[]>([]);
  const [linkTypes, setLinkTypes] = useState<LinkTypeOut[]>([]);
  const [selectedTypeCode, setSelectedTypeCode] = useState<string>("");

  // 模式切换：list（常规浏览） | hybrid（混合语义检索）
  const [mode, setMode] = useState<"list" | "hybrid">("list");

  // 列表模式状态
  const [keyword, setKeyword] = useState("");
  const [stateFilter, setStateFilter] = useState("");
  const [page, setPage] = useState(1);
  const [total, setTotal] = useState(0);
  const [objects, setObjects] = useState<ObjectOut[]>([]);
  const [loading, setLoading] = useState(false);

  // 混合检索模式状态
  const [semanticQuery, setSemanticQuery] = useState("");
  const [propFilters, setPropFilters] = useState<FilterDraft[]>([]);
  const [expandDepth, setExpandDepth] = useState(1);
  const [searchResult, setSearchResult] = useState<HybridSearchOut | null>(null);
  const [searching, setSearching] = useState(false);

  // 向量同步状态
  const [syncingEmb, setSyncingEmb] = useState(false);

  // 详情抽屉 & 新建/编辑弹窗
  const [detailObj, setDetailObj] = useState<ObjectOut | null>(null);
  const [formOpen, setFormOpen] = useState(false);
  const [editingObj, setEditingObj] = useState<ObjectOut | null>(null);
  const [externalId, setExternalId] = useState("");
  const [formValues, setFormValues] = useState<Record<string, unknown>>({});
  const [formErr, setFormErr] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const handleFormChange = useCallback(
    (vals: Record<string, unknown>, err: string | null) => {
      setFormValues(vals);
      setFormErr(err);
    },
    []
  );

  // 初始化元模型
  useEffect(() => {
    const init = async () => {
      try {
        const [ots, lts] = await Promise.all([
          ontologyApi.listObjectTypes("active"),
          ontologyApi.listLinkTypes(),
        ]);
        setObjectTypes(ots);
        setLinkTypes(lts);
        if (ots.length > 0) {
          const preferred = ots.find((o) => o.code === "house") || ots[0];
          setSelectedTypeCode(preferred.code);
        }
      } catch (err) {
        toast.error("加载对象类型失败", err instanceof ApiError ? err.message : String(err));
      }
    };
    init();
  }, []);

  const otById = useMemo(
    () => new Map(objectTypes.map((o) => [o.id, o])),
    [objectTypes]
  );
  const currentOt = useMemo(
    () => objectTypes.find((o) => o.code === selectedTypeCode) || null,
    [objectTypes, selectedTypeCode]
  );
  const formOt = useMemo(
    () => (editingObj ? otById.get(editingObj.object_type_id) || currentOt : currentOt),
    [editingObj, otById, currentOt]
  );

  const loadList = useCallback(async () => {
    if (!selectedTypeCode) return;
    setLoading(true);
    try {
      const res = await ontologyApi.listObjects({
        object_type_code: selectedTypeCode,
        state: stateFilter || undefined,
        keyword: keyword.trim() || undefined,
        page,
        page_size: 15,
      });
      setObjects(res.items);
      setTotal(res.total);
    } catch (err) {
      toast.error("查询实例失败", err instanceof ApiError ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, [selectedTypeCode, stateFilter, keyword, page]);

  useEffect(() => {
    if (mode === "list") {
      loadList();
    }
  }, [mode, loadList]);

  const runHybridSearch = async () => {
    const parsedFilters: PropertyFilter[] = [];
    for (const f of propFilters) {
      if (!f.field.trim() || !f.rawValue.trim()) continue;
      let val: unknown = f.rawValue.trim();
      const propDef = currentOt?.properties_schema.find((p) => p.name === f.field);

      if (f.op === "in") {
        val = f.rawValue
          .split(/[,，]/)
          .map((s) => s.trim())
          .filter(Boolean);
      } else if (propDef?.type === "int") {
        val = parseInt(f.rawValue, 10);
      } else if (propDef?.type === "float") {
        val = parseFloat(f.rawValue);
      } else if (propDef?.type === "bool") {
        val = f.rawValue === "true";
      } else if (!Number.isNaN(Number(f.rawValue)) && ["gt", "gte", "lt", "lte"].includes(f.op)) {
        val = Number(f.rawValue);
      }
      parsedFilters.push({ field: f.field, op: f.op, value: val });
    }

    setSearching(true);
    try {
      const res = await ontologyApi.hybridSearch({
        query: semanticQuery.trim() || null,
        object_type_codes: selectedTypeCode ? [selectedTypeCode] : null,
        property_filters: parsedFilters,
        top_k: 15,
        min_score: 0.0,
        expand_depth: expandDepth,
        expand_direction: "both",
      });
      setSearchResult(res);
    } catch (err) {
      toast.error("混合检索失败", err instanceof ApiError ? err.message : String(err));
    } finally {
      setSearching(false);
    }
  };

  const handleSyncEmbeddings = async () => {
    setSyncingEmb(true);
    try {
      const stats = await ontologyApi.syncEmbeddings({
        object_type_code: selectedTypeCode || null,
        include_failed: true,
        force_rebuild: false,
        limit: 100,
      });
      toast.success(
        "向量同步完成",
        `处理 ${stats.processed} 条 · 成功 ${stats.succeeded} · 失败 ${stats.failed}`
      );
      if (mode === "list") loadList();
    } catch (err) {
      toast.error("向量同步失败", err instanceof ApiError ? err.message : String(err));
    } finally {
      setSyncingEmb(false);
    }
  };

  const openCreateModal = () => {
    if (!currentOt) {
      toast.error("请先在左侧选择一个对象类型");
      return;
    }
    setEditingObj(null);
    setExternalId("");
    setFormValues({});
    setFormErr(null);
    setFormOpen(true);
  };

  const openEditModal = (obj: ObjectOut) => {
    const ot = otById.get(obj.object_type_id);
    if (ot && ot.code !== selectedTypeCode) {
      setSelectedTypeCode(ot.code);
    }
    setEditingObj(obj);
    setExternalId(obj.external_id || "");
    setFormValues(obj.properties || {});
    setFormErr(null);
    setFormOpen(true);
  };

  const handleSaveObject = async () => {
    if (!formOt) return;
    if (formErr) {
      toast.error("表单校验未通过", formErr);
      return;
    }
    setSaving(true);
    try {
      if (editingObj) {
        const updated = await ontologyApi.updateObject(editingObj.id, {
          properties: formValues,
          expected_version: editingObj.version,
        });
        toast.success("实例更新成功", updated.title);
        if (detailObj?.id === updated.id) setDetailObj(updated);
      } else {
        const created = await ontologyApi.createObject({
          object_type_code: formOt.code,
          external_id: externalId.trim() || null,
          properties: formValues,
        });
        toast.success("实例创建成功", created.title);
      }
      setFormOpen(false);
      if (mode === "list") await loadList();
      else await runHybridSearch();
    } catch (err) {
      toast.error("保存失败", err instanceof ApiError ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  };

  const handleDeleteObject = async (obj: ObjectOut) => {
    const ok = await confirm({
      title: `删除对象实例「${obj.title}」`,
      description: "删除后该实例及其所有关联关系边将被一并清理，且无法撤销。",
      confirmText: "确认删除",
      variant: "destructive",
    });
    if (!ok) return;
    try {
      await ontologyApi.deleteObject(obj.id);
      toast.success("已删除对象实例", obj.title);
      setDetailObj(null);
      if (mode === "list") await loadList();
      else await runHybridSearch();
    } catch (err) {
      toast.error("删除失败", err instanceof ApiError ? err.message : String(err));
    }
  };

  // 动态表格预览列（跳过 title_field 和 state_field，取前 4 个有信息量的字段）
  const previewColumns = useMemo(() => {
    if (!currentOt) return [];
    return currentOt.properties_schema
      .filter(
        (p) =>
          p.name !== currentOt.title_field &&
          p.name !== currentOt.state_config?.field
      )
      .slice(0, 4);
  }, [currentOt]);

  const stateOptions = useMemo(() => {
    if (!currentOt?.state_config) return [];
    const prop = currentOt.properties_schema.find(
      (p) => p.name === currentOt.state_config?.field
    );
    return prop?.enum_values || [];
  }, [currentOt]);

  const totalPages = Math.max(1, Math.ceil(total / 15));

  return (
    <div className="flex h-full overflow-hidden">
      {/* 左侧 ObjectType 侧边选择栏 */}
      <aside className="w-56 shrink-0 border-r border-border bg-card/40 flex flex-col overflow-hidden">
        <div className="px-3.5 py-3 border-b border-border">
          <div className="text-xs font-semibold">实体类型目录</div>
          <div className="text-[11px] text-muted-foreground mt-0.5">
            按元模型切换数据视图
          </div>
        </div>
        <div className="flex-1 overflow-y-auto p-2 space-y-1">
          {mode === "hybrid" && (
            <button
              onClick={() => setSelectedTypeCode("")}
              className={cn(
                "w-full flex items-center justify-between rounded-lg px-2.5 py-2 text-xs font-medium transition-colors text-left",
                selectedTypeCode === ""
                  ? "bg-primary/10 text-primary"
                  : "text-muted-foreground hover:bg-accent hover:text-foreground"
              )}
            >
              <span>全部对象类型</span>
              <Badge variant="outline" className="text-[10px]">
                ALL
              </Badge>
            </button>
          )}
          {objectTypes.map((ot) => {
            const color = getTypeColor(ot.code);
            const active = selectedTypeCode === ot.code;
            return (
              <button
                key={ot.id}
                onClick={() => {
                  setSelectedTypeCode(ot.code);
                  setStateFilter("");
                  setPage(1);
                }}
                className={cn(
                  "w-full flex items-center justify-between gap-2 rounded-lg px-2.5 py-2 text-xs font-medium transition-colors text-left",
                  active
                    ? "bg-primary/10 text-primary"
                    : "text-muted-foreground hover:bg-accent hover:text-foreground"
                )}
              >
                <div className="flex items-center gap-2 min-w-0">
                  <span className={cn("h-2 w-2 rounded-full shrink-0", color.dot)} />
                  <div className="min-w-0">
                    <div className="truncate">{ot.name}</div>
                    <div className="font-mono text-[10px] opacity-70 truncate">
                      {ot.code}
                    </div>
                  </div>
                </div>
                {ot.embedding_config?.enabled && (
                  <Sparkles className="h-3 w-3 shrink-0 opacity-70" />
                )}
              </button>
            );
          })}
        </div>
      </aside>

      {/* 右侧主工作区 */}
      <div className="flex-1 flex flex-col min-w-0 overflow-hidden">
        {/* 顶部工具条 */}
        <div className="flex items-center justify-between gap-3 border-b border-border bg-card/50 px-5 py-2.5 flex-wrap shrink-0">
          <div className="inline-flex rounded-lg bg-muted p-1">
            <button
              onClick={() => {
                setMode("list");
                if (!selectedTypeCode && objectTypes[0]) {
                  setSelectedTypeCode(objectTypes[0].code);
                }
              }}
              className={cn(
                "flex items-center gap-1.5 rounded-md px-3 py-1 text-xs font-medium transition-all",
                mode === "list"
                  ? "bg-card text-foreground shadow-sm"
                  : "text-muted-foreground hover:text-foreground"
              )}
            >
              <Database className="h-3.5 w-3.5" />
              常规浏览
            </button>
            <button
              onClick={() => setMode("hybrid")}
              className={cn(
                "flex items-center gap-1.5 rounded-md px-3 py-1 text-xs font-medium transition-all",
                mode === "hybrid"
                  ? "bg-card text-foreground shadow-sm"
                  : "text-muted-foreground hover:text-foreground"
              )}
            >
              <Sparkles className="h-3.5 w-3.5" />
              混合语义检索 + 图谱
            </button>
          </div>

          <div className="flex items-center gap-2">
            {isAdmin && (
              <Button
                variant="outline"
                size="sm"
                onClick={handleSyncEmbeddings}
                disabled={syncingEmb}
              >
                <RefreshCw className={`h-3.5 w-3.5 ${syncingEmb ? "animate-spin" : ""}`} />
                同步向量
              </Button>
            )}
            <Button size="sm" onClick={openCreateModal} disabled={!currentOt}>
              <Plus className="h-3.5 w-3.5" />
              新建{currentOt ? currentOt.name : "实例"}
            </Button>
          </div>
        </div>

        {/* 模式 A：常规列表浏览 */}
        {mode === "list" ? (
          <div className="flex-1 flex flex-col overflow-hidden p-5 gap-4">
            {/* 筛选栏 */}
            <div className="flex items-center gap-2.5 flex-wrap shrink-0">
              <div className="relative flex-1 min-w-[220px] max-w-md">
                <Search className="pointer-events-none absolute left-3 top-2.5 h-3.5 w-3.5 text-muted-foreground" />
                <Input
                  value={keyword}
                  onChange={(e) => {
                    setKeyword(e.target.value);
                    setPage(1);
                  }}
                  placeholder={`按标题搜索${currentOt?.name || "实例"}...`}
                  className="pl-8 h-8 text-xs"
                />
              </div>
              {stateOptions.length > 0 && (
                <SelectField
                  value={stateFilter}
                  onValueChange={(v) => {
                    setStateFilter(v);
                    setPage(1);
                  }}
                  className="w-40 h-8 text-xs"
                  options={[
                    { value: "", label: "全部状态" },
                    ...stateOptions.map((st) => ({ value: st, label: st })),
                  ]}
                />
              )}
              <Button variant="outline" size="sm" onClick={loadList} disabled={loading}>
                <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
                刷新
              </Button>
              <span className="ml-auto text-xs text-muted-foreground">
                共 {total} 条记录
              </span>
            </div>

            {/* 动态数据表 */}
            <Card className="flex-1 flex flex-col overflow-hidden">
              {loading ? (
                <div className="flex flex-1 items-center justify-center gap-2 text-xs text-muted-foreground">
                  <Loader2 className="h-4 w-4 animate-spin" />
                  加载数据中...
                </div>
              ) : objects.length === 0 ? (
                <EmptyState
                  icon={<Database className="h-6 w-6" />}
                  title="暂无对象实例"
                  description="点击右上角「新建」按钮录入第一条本体实例，或运行演示初始化脚本。"
                />
              ) : (
                <div className="flex-1 overflow-auto">
                  <table className="w-full text-xs">
                    <thead className="sticky top-0 z-10 bg-muted/80 backdrop-blur border-b border-border">
                      <tr className="text-left text-muted-foreground">
                        <th className="px-4 py-2.5 font-medium">标题 / 标识</th>
                        {previewColumns.map((col) => (
                          <th key={col.name} className="px-3 py-2.5 font-medium">
                            {col.label}
                          </th>
                        ))}
                        <th className="px-3 py-2.5 font-medium">状态</th>
                        <th className="px-3 py-2.5 font-medium">向量</th>
                        <th className="px-3 py-2.5 font-medium">更新时间</th>
                        <th className="px-4 py-2.5 font-medium text-right">操作</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-border/60">
                      {objects.map((obj) => {
                        const thumbUrl = extractPrimaryImageUrl(obj.properties);
                        return (
                          <tr
                            key={obj.id}
                            onClick={() => setDetailObj(obj)}
                            className="cursor-pointer hover:bg-muted/35 transition-colors"
                          >
                            <td className="px-4 py-2.5 max-w-[280px]">
                              <div className="flex items-center gap-2.5 min-w-0">
                                {thumbUrl && (
                                  <div
                                    className="h-9 w-9 shrink-0 rounded-md border border-border overflow-hidden flex items-center justify-center p-0.5"
                                    style={CHECKERBOARD_BG_STYLE}
                                  >
                                    <img
                                      src={thumbUrl}
                                      alt={obj.title}
                                      loading="lazy"
                                      className="max-h-full max-w-full object-contain"
                                    />
                                  </div>
                                )}
                                <div className="min-w-0">
                                  <div className="font-medium text-foreground truncate">
                                    {obj.title}
                                  </div>
                                  <div className="font-mono text-[10px] text-muted-foreground truncate mt-0.5">
                                    {obj.external_id || obj.id.slice(0, 12)} · v{obj.version}
                                  </div>
                                </div>
                              </div>
                            </td>
                            {previewColumns.map((col) => {
                              const rawVal = obj.properties?.[col.name];
                              return (
                                <td
                                  key={col.name}
                                  className="px-3 py-2.5 text-foreground/90 max-w-[160px] truncate"
                                >
                                  {isImageUrlValue(rawVal) ? (
                                    <div
                                      className="h-8 w-8 rounded border border-border overflow-hidden flex items-center justify-center p-0.5"
                                      style={CHECKERBOARD_BG_STYLE}
                                    >
                                      <img
                                        src={rawVal}
                                        alt={col.label}
                                        loading="lazy"
                                        className="max-h-full max-w-full object-contain"
                                      />
                                    </div>
                                  ) : (
                                    formatPropertyValue(rawVal)
                                  )}
                                </td>
                              );
                            })}
                            <td className="px-3 py-2.5">
                              {obj.state ? (
                                <Badge variant="info" className="font-mono">
                                  {obj.state}
                                </Badge>
                              ) : (
                                <span className="text-muted-foreground">—</span>
                              )}
                            </td>
                            <td className="px-3 py-2.5">
                              <Badge
                                variant={
                                  obj.embedding_status === "ready"
                                    ? "success"
                                    : obj.embedding_status === "failed"
                                      ? "destructive"
                                      : "secondary"
                                }
                              >
                                {obj.embedding_status}
                              </Badge>
                            </td>
                            <td className="px-3 py-2.5 font-mono text-[11px] text-muted-foreground whitespace-nowrap">
                              {formatShortTime(obj.updated_at)}
                            </td>
                            <td
                              className="px-4 py-2.5 text-right whitespace-nowrap"
                              onClick={(e) => e.stopPropagation()}
                            >
                              <Button
                                size="xs"
                                variant="outline"
                                onClick={() => setDetailObj(obj)}
                              >
                                <Network className="h-3 w-3" />
                                详情/图谱
                              </Button>
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}

              {/* 分页栏 */}
              {totalPages > 1 && (
                <div className="flex items-center justify-between border-t border-border px-4 py-2 text-xs text-muted-foreground shrink-0">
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
            </Card>
          </div>
        ) : (
          /* 模式 B：pgvector 混合语义检索 + JSONB 过滤 + 合并图谱 */
          <div className="flex-1 overflow-y-auto p-5 space-y-4">
            <Card className="p-4 space-y-3">
              <div className="flex items-center gap-2.5 flex-wrap">
                <div className="relative flex-1 min-w-[260px]">
                  <Sparkles className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-primary" />
                  <Input
                    value={semanticQuery}
                    onChange={(e) => setSemanticQuery(e.target.value)}
                    onKeyDown={(e) => e.key === "Enter" && runHybridSearch()}
                    placeholder="输入自然语言语义查询，例如：近地铁南北通透适合刚需的三居室（可留空做纯属性过滤）"
                    className="pl-9 text-xs"
                  />
                </div>
                <div className="flex items-center gap-1.5">
                  <Label className="text-muted-foreground whitespace-nowrap">
                    联动图展开
                  </Label>
                  <SelectField
                    value={String(expandDepth)}
                    onValueChange={(v) => setExpandDepth(Number(v))}
                    className="w-28 h-9 text-xs"
                    options={[
                      { value: "0", label: "不展开" },
                      { value: "1", label: "1 跳子图" },
                      { value: "2", label: "2 跳子图" },
                      { value: "3", label: "3 跳子图" },
                    ]}
                  />
                </div>
                <Button size="sm" onClick={runHybridSearch} disabled={searching}>
                  {searching ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Search className="h-3.5 w-3.5" />
                  )}
                  执行混合检索
                </Button>
              </div>

              {/* JSONB 结构化属性过滤条 */}
              <div className="space-y-2 pt-1 border-t border-border/60">
                <div className="flex items-center justify-between">
                  <span className="flex items-center gap-1.5 text-[11px] font-medium text-muted-foreground">
                    <Filter className="h-3 w-3" />
                    结构化 JSONB 属性过滤 (AND 组合，如 total_price &lt;= 200 且 rooms = 3)
                  </span>
                  <Button
                    type="button"
                    variant="outline"
                    size="xs"
                    onClick={() =>
                      setPropFilters((prev) => [
                        ...prev,
                        {
                          field: currentOt?.properties_schema[0]?.name || "",
                          op: "lte",
                          rawValue: "",
                        },
                      ])
                    }
                  >
                    <Plus className="h-3 w-3" />
                    添加条件
                  </Button>
                </div>

                {propFilters.map((f, idx) => (
                  <div key={idx} className="grid grid-cols-12 gap-2 items-center">
                    <div className="col-span-4">
                      {currentOt ? (
                        <SelectField
                          className="h-8 text-xs font-mono"
                          value={f.field}
                          onValueChange={(v) =>
                            setPropFilters((prev) =>
                              prev.map((row, i) =>
                                i === idx ? { ...row, field: v } : row
                              )
                            )
                          }
                          options={currentOt.properties_schema.map((p) => ({
                            value: p.name,
                            label: `${p.label} (${p.name})`,
                          }))}
                        />
                      ) : (
                        <Input
                          className="h-8 text-xs font-mono"
                          placeholder="属性名，如 total_price"
                          value={f.field}
                          onChange={(e) =>
                            setPropFilters((prev) =>
                              prev.map((row, i) =>
                                i === idx ? { ...row, field: e.target.value } : row
                              )
                            )
                          }
                        />
                      )}
                    </div>
                    <div className="col-span-3">
                      <SelectField
                        className="h-8 text-xs"
                        value={f.op}
                        onValueChange={(v) =>
                          setPropFilters((prev) =>
                            prev.map((row, i) =>
                              i === idx ? { ...row, op: v as PropertyFilterOp } : row
                            )
                          )
                        }
                        options={FILTER_OPS}
                      />
                    </div>
                    <div className="col-span-4">
                      <Input
                        className="h-8 text-xs"
                        placeholder="过滤值（如 200）"
                        value={f.rawValue}
                        onChange={(e) =>
                          setPropFilters((prev) =>
                            prev.map((row, i) =>
                              i === idx ? { ...row, rawValue: e.target.value } : row
                            )
                          )
                        }
                      />
                    </div>
                    <div className="col-span-1 flex justify-end">
                      <Button
                        type="button"
                        variant="ghost"
                        size="icon"
                        className="h-7 w-7 text-muted-foreground hover:text-destructive"
                        onClick={() =>
                          setPropFilters((prev) => prev.filter((_, i) => i !== idx))
                        }
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </Button>
                    </div>
                  </div>
                ))}
              </div>
            </Card>

            {/* 检索结果区 */}
            {searchResult && (
              <div className="grid grid-cols-1 xl:grid-cols-12 gap-4">
                <Card
                  className={cn(
                    "overflow-hidden",
                    searchResult.graph ? "xl:col-span-5" : "xl:col-span-12"
                  )}
                >
                  <div className="border-b border-border px-4 py-2.5 flex items-center justify-between">
                    <span className="text-xs font-semibold">
                      命中实体 ({searchResult.hits.length})
                    </span>
                    <span className="text-[11px] text-muted-foreground">
                      点击卡片查看详情与图谱
                    </span>
                  </div>
                  {searchResult.hits.length === 0 ? (
                    <EmptyState
                      icon={<Search className="h-5 w-5" />}
                      title="未命中符合条件的实体"
                      description="请尝试放宽属性过滤条件或调整语义描述。"
                    />
                  ) : (
                    <div className="divide-y divide-border/60 max-h-[520px] overflow-y-auto">
                      {searchResult.hits.map((hit) => {
                        const ot = otById.get(hit.object.object_type_id);
                        const hitThumb = extractPrimaryImageUrl(hit.object.properties);
                        return (
                          <div
                            key={hit.object.id}
                            onClick={() => setDetailObj(hit.object)}
                            className="p-3.5 cursor-pointer hover:bg-muted/35 transition-colors flex items-start gap-3"
                          >
                            {hitThumb && (
                              <div
                                className="h-11 w-11 shrink-0 rounded-md border border-border overflow-hidden flex items-center justify-center p-0.5"
                                style={CHECKERBOARD_BG_STYLE}
                              >
                                <img
                                  src={hitThumb}
                                  alt={hit.object.title}
                                  loading="lazy"
                                  className="max-h-full max-w-full object-contain"
                                />
                              </div>
                            )}
                            <div className="min-w-0 flex-1 space-y-1.5">
                              <div className="flex items-center justify-between gap-2">
                                <div className="flex items-center gap-1.5 min-w-0">
                                  <Badge variant="outline" className="text-[10px]">
                                    {ot?.name || "对象"}
                                  </Badge>
                                  <span className="text-xs font-semibold truncate">
                                    {hit.object.title}
                                  </span>
                                </div>
                                {hit.score !== null && (
                                  <Badge variant="success" className="font-mono shrink-0">
                                    {(hit.score * 100).toFixed(1)}%
                                  </Badge>
                                )}
                              </div>
                              <div className="flex flex-wrap gap-x-3 gap-y-1 text-[11px] text-muted-foreground">
                                {Object.entries(hit.object.properties || {})
                                  .filter(([, v]) => !isImageUrlValue(v))
                                  .slice(0, 4)
                                  .map(([k, v]) => (
                                    <span key={k}>
                                      <span className="font-mono">{k}:</span>{" "}
                                      {formatPropertyValue(v)}
                                    </span>
                                  ))}
                              </div>
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  )}
                </Card>

                {searchResult.graph && (
                  <Card className="xl:col-span-7 flex flex-col overflow-hidden h-[560px]">
                    <div className="border-b border-border px-4 py-2.5 flex items-center justify-between shrink-0">
                      <span className="text-xs font-semibold flex items-center gap-1.5">
                        <Network className="h-3.5 w-3.5 text-primary" />
                        多起点合并关联子图（{expandDepth} 跳）
                      </span>
                      <span className="font-mono text-[11px] text-muted-foreground">
                        {searchResult.graph.nodes.length} 节点 ·{" "}
                        {searchResult.graph.edges.length} 边
                      </span>
                    </div>
                    <div className="flex-1 min-h-0 p-2">
                      <InstanceSubgraph
                        rootId={searchResult.hits[0]?.object.id}
                        nodesData={searchResult.graph.nodes}
                        edgesData={searchResult.graph.edges}
                        objectTypes={objectTypes}
                        linkTypes={linkTypes}
                        onInspectObject={(obj) => setDetailObj(obj)}
                      />
                    </div>
                  </Card>
                )}
              </div>
            )}
          </div>
        )}
      </div>

      {/* 对象详情与 1~3 跳图谱宽抽屉 */}
      <ObjectDetailDrawer
        object={detailObj}
        objectTypes={objectTypes}
        linkTypes={linkTypes}
        isAdmin={isAdmin}
        onClose={() => setDetailObj(null)}
        onEdit={(obj) => openEditModal(obj)}
        onDelete={handleDeleteObject}
        onSelectObject={(obj) => setDetailObj(obj)}
        onObjectUpdated={(updated) => {
          setDetailObj(updated);
          setObjects((prev) =>
            prev.map((item) => (item.id === updated.id ? updated : item))
          );
        }}
      />

      {/* 新建 / 编辑动态 Schema 弹窗 */}
      <Dialog open={formOpen} onOpenChange={setFormOpen}>
        <DialogContent size="sheet">
          <DialogHeader>
            <DialogTitle>
              {editingObj
                ? `编辑 ${formOt?.name || "实例"}：${editingObj.title}`
                : `新建 ${formOt?.name || "实例"}`}
            </DialogTitle>
            <DialogDescription>
              表单字段与校验规则由 <code className="font-mono">{formOt?.code}</code>{" "}
              元模型自动生成。
              {editingObj && `（乐观锁版本 v${editingObj.version}）`}
            </DialogDescription>
          </DialogHeader>
          <DialogBody className="space-y-4">
            {!editingObj && (
              <div className="space-y-1.5">
                <Label>外部业务系统主键 external_id（可选，用于幂等同步）</Label>
                <Input
                  value={externalId}
                  onChange={(e) => setExternalId(e.target.value)}
                  placeholder="例如：HOUSE_XF_9_1_301"
                  className="font-mono"
                />
              </div>
            )}

            {formOt && (
              <DynamicPropertyForm
                schema={formOt.properties_schema}
                stateConfig={formOt.state_config}
                initialValues={editingObj?.properties}
                currentState={editingObj?.state}
                isEdit={Boolean(editingObj)}
                onChange={handleFormChange}
              />
            )}
          </DialogBody>
          <DialogFooter>
            <Button variant="outline" size="sm" onClick={() => setFormOpen(false)}>
              取消
            </Button>
            <Button size="sm" onClick={handleSaveObject} disabled={saving}>
              {saving ? "提交中..." : "保存实例"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
