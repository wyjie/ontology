import {
  Code2,
  Copy,
  Edit3,
  FileText,
  Layers,
  Link2,
  Loader2,
  Plus,
  RefreshCw,
  Table2,
  Trash2,
  Unlink,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { ApiError } from "@/api/client";
import { knowledgeApi } from "@/api/knowledge";
import { ontologyApi } from "@/api/ontology";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Combobox, type ComboboxOption } from "@/components/ui/combobox";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { EmptyState } from "@/components/ui/empty-state";
import { SelectField } from "@/components/ui/select";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { cn, formatDateTime } from "@/lib/utils";
import { confirm } from "@/stores/confirmStore";
import { toast } from "@/stores/toastStore";
import {
  DOC_RELATION_LABELS,
  DOC_STATUS_LABELS,
  DOC_TYPE_LABELS,
  type DocLinkRelation,
  type KnowledgeChunkOut,
  type KnowledgeDocumentOut,
} from "@/types/knowledge";

interface DocumentDetailDrawerProps {
  docId: string | null;
  highlightChunkIndex?: number | null;
  onClose: () => void;
  onUpdated?: () => void;
  onEditMarkdown?: (doc: KnowledgeDocumentOut) => void;
}

export function DocumentDetailDrawer({
  docId,
  highlightChunkIndex = null,
  onClose,
  onUpdated,
  onEditMarkdown,
}: DocumentDetailDrawerProps) {
  const [tab, setTab] = useState("chunks");
  const [doc, setDoc] = useState<KnowledgeDocumentOut | null>(null);
  const [chunks, setChunks] = useState<KnowledgeChunkOut[]>([]);
  const [loading, setLoading] = useState(false);
  const [reparsing, setReparsing] = useState(false);
  const [rawSourceMode, setRawSourceMode] = useState(false);

  // 挂载本体对象状态
  const [objectOptions, setObjectOptions] = useState<ComboboxOption[]>([]);
  const [bindObjId, setBindObjId] = useState("");
  const [bindRelation, setBindRelation] = useState<DocLinkRelation>("primary");
  const [binding, setBinding] = useState(false);

  const highlightRef = useRef<HTMLDivElement | null>(null);

  const loadDetail = useCallback(async (id: string) => {
    setLoading(true);
    try {
      const [d, chRes] = await Promise.all([
        knowledgeApi.getDocument(id),
        knowledgeApi.listChunks(id, 1, 200),
      ]);
      setDoc(d);
      setChunks(chRes.items);
    } catch (err) {
      toast.error("加载文档详情失败", err instanceof ApiError ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!docId) {
      setDoc(null);
      setChunks([]);
      return;
    }
    setTab("chunks");
    loadDetail(docId);
  }, [docId, loadDetail]);

  // 自动轮询进行中的解析状态
  useEffect(() => {
    if (!doc || !["queued", "parsing", "embedding"].includes(doc.status)) return;
    const timer = window.setInterval(() => {
      loadDetail(doc.id);
    }, 2000);
    return () => window.clearInterval(timer);
  }, [doc, loadDetail]);

  // 高亮分块自动滚入视野（AI 对话角标跳转时）
  useEffect(() => {
    if (highlightChunkIndex !== null && highlightChunkIndex !== undefined && chunks.length > 0) {
      setTimeout(() => {
        highlightRef.current?.scrollIntoView({ behavior: "smooth", block: "center" });
      }, 120);
    }
  }, [highlightChunkIndex, chunks.length]);

  useEffect(() => {
    if (tab !== "links" || !docId) return;
    Promise.all([
      ontologyApi.listObjectTypes(),
      ontologyApi.listObjects({ page: 1, page_size: 100 }),
    ])
      .then(([types, objs]) => {
        const typeMap = new Map(types.map((t) => [t.id, t]));
        setObjectOptions(
          objs.items.map((o) => {
            const t = typeMap.get(o.object_type_id);
            return {
              value: o.id,
              label: o.title,
              badge: t ? t.name : undefined,
              subtitle: o.external_id || undefined,
            };
          })
        );
      })
      .catch(() => {});
  }, [tab, docId]);

  const handleReparse = async () => {
    if (!doc) return;
    setReparsing(true);
    try {
      const updated = await knowledgeApi.reparseDocument(doc.id);
      setDoc(updated);
      toast.success("已重新提交解析与向量化任务");
      onUpdated?.();
    } catch (err) {
      toast.error("重新解析失败", err instanceof ApiError ? err.message : String(err));
    } finally {
      setReparsing(false);
    }
  };

  const handleDelete = async () => {
    if (!doc) return;
    const ok = await confirm({
      title: `删除文档「${doc.title}」？`,
      description: "将同步清理该文档的所有向量分块、对象挂载关系及存储原件，操作不可撤销。",
      confirmText: "确认删除",
      variant: "destructive",
    });
    if (!ok) return;
    try {
      await knowledgeApi.deleteDocument(doc.id);
      toast.success("文档已删除");
      onUpdated?.();
      onClose();
    } catch (err) {
      toast.error("删除失败", err instanceof ApiError ? err.message : String(err));
    }
  };

  const handleBind = async () => {
    if (!doc || !bindObjId) return;
    setBinding(true);
    try {
      const updated = await knowledgeApi.bindLinks(doc.id, [bindObjId], bindRelation);
      setDoc((prev) => (prev ? { ...prev, links: updated.links, linked_object_ids: updated.linked_object_ids } : updated));
      setBindObjId("");
      toast.success("已挂载本体对象");
      onUpdated?.();
    } catch (err) {
      toast.error("挂载失败", err instanceof ApiError ? err.message : String(err));
    } finally {
      setBinding(false);
    }
  };

  const handleUnbind = async (objectId: string) => {
    if (!doc) return;
    try {
      const updated = await knowledgeApi.unbindLink(doc.id, objectId);
      setDoc((prev) => (prev ? { ...prev, links: updated.links, linked_object_ids: updated.linked_object_ids } : updated));
      toast.success("已解除挂载");
      onUpdated?.();
    } catch (err) {
      toast.error("解绑失败", err instanceof ApiError ? err.message : String(err));
    }
  };

  const statusBadgeVariant = (status?: string) => {
    if (status === "ready") return "success";
    if (status === "failed") return "destructive";
    return "warning";
  };

  return (
    <Dialog open={Boolean(docId)} onOpenChange={(o) => !o && onClose()}>
      <DialogContent size="sheet-wide">
        {loading && !doc ? (
          <div className="flex h-full items-center justify-center gap-2 text-xs text-muted-foreground">
            <Loader2 className="h-4 w-4 animate-spin text-primary" />
            加载文档与分块...
          </div>
        ) : doc ? (
          <>
            <DialogHeader>
              <div className="flex items-start justify-between gap-3 pr-6">
                <div className="min-w-0">
                  <div className="flex items-center gap-1.5 flex-wrap">
                    <Badge variant="default">{DOC_TYPE_LABELS[doc.doc_type] || doc.doc_type}</Badge>
                    <Badge variant={statusBadgeVariant(doc.status)}>
                      {["queued", "parsing", "embedding"].includes(doc.status) && (
                        <Loader2 className="h-2.5 w-2.5 animate-spin mr-1" />
                      )}
                      {DOC_STATUS_LABELS[doc.status] || doc.status}
                    </Badge>
                    <Badge variant="outline" className="font-mono text-[10px]">
                      .{doc.file_ext}
                    </Badge>
                    <Badge variant="secondary" className="font-mono text-[10px]">
                      {doc.chunk_count} 分块
                    </Badge>
                    <span className="text-[11px] text-muted-foreground font-mono">
                      存储: {doc.storage_backend}
                    </span>
                  </div>
                  <DialogTitle className="mt-1.5 truncate">{doc.title}</DialogTitle>
                  <DialogDescription className="text-[11px] mt-0.5 flex flex-wrap gap-x-3 gap-y-0.5">
                    <span>更新于 {formatDateTime(doc.updated_at)}</span>
                    {doc.file_name && <span className="font-mono">{doc.file_name}</span>}
                    {doc.tags.length > 0 && <span>标签：{doc.tags.join(" / ")}</span>}
                  </DialogDescription>
                </div>

                <div className="flex items-center gap-1.5 shrink-0">
                  {doc.source_type === "markdown" && onEditMarkdown && (
                    <Button
                      size="xs"
                      variant="outline"
                      onClick={() => onEditMarkdown(doc)}
                    >
                      <Edit3 className="h-3 w-3" />
                      编辑正文
                    </Button>
                  )}
                  <Button
                    size="xs"
                    variant="outline"
                    onClick={handleReparse}
                    disabled={reparsing}
                  >
                    <RefreshCw className={cn("h-3 w-3", reparsing && "animate-spin")} />
                    重解析
                  </Button>
                  <Button
                    size="xs"
                    variant="outline"
                    className="text-destructive hover:bg-destructive/10"
                    onClick={handleDelete}
                  >
                    <Trash2 className="h-3 w-3" />
                    删除
                  </Button>
                </div>
              </div>
              {doc.error_message && (
                <div className="mt-2 rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-rose-600 dark:text-rose-300">
                  解析/向量化异常：{doc.error_message}
                </div>
              )}
            </DialogHeader>

            <Tabs
              value={tab}
              onValueChange={setTab}
              className="flex flex-1 flex-col overflow-hidden"
            >
              <div className="border-b border-border px-5 py-2 bg-muted/20 shrink-0">
                <TabsList>
                  <TabsTrigger value="chunks">
                    <Layers className="h-3.5 w-3.5" />
                    阅读顺序分块 ({chunks.length})
                  </TabsTrigger>
                  <TabsTrigger value="markdown">
                    <FileText className="h-3.5 w-3.5" />
                    归档全文
                  </TabsTrigger>
                  <TabsTrigger value="links">
                    <Link2 className="h-3.5 w-3.5" />
                    挂载本体对象 ({doc.links.length})
                  </TabsTrigger>
                </TabsList>
              </div>

              {/* Tab 1: 阅读顺序分块检查器 */}
              <TabsContent value="chunks" className="flex-1 overflow-y-auto p-5 space-y-3">
                {chunks.length === 0 ? (
                  <EmptyState
                    icon={<Layers className="h-7 w-7" />}
                    title={
                      ["queued", "parsing", "embedding"].includes(doc.status)
                        ? "正在按阅读顺序解析与向量化..."
                        : "暂无解析分块"
                    }
                    description="完成解析后将严格按照文档真实阅读流展示所有分块与章节路径面包屑。"
                  />
                ) : (
                  chunks.map((ch) => {
                    const isHighlighted =
                      highlightChunkIndex !== null &&
                      highlightChunkIndex !== undefined &&
                      ch.chunk_index === highlightChunkIndex;
                    return (
                      <div
                        key={ch.id}
                        ref={isHighlighted ? highlightRef : undefined}
                        className={cn(
                          "rounded-xl border bg-card transition-all overflow-hidden",
                          isHighlighted
                            ? "border-primary ring-2 ring-primary/35 shadow-md"
                            : "border-border"
                        )}
                      >
                        <div className="flex items-center justify-between gap-2 border-b border-border/70 bg-muted/25 px-3.5 py-2 text-[11px]">
                          <div className="flex items-center gap-2 min-w-0">
                            <span className="font-mono font-semibold text-primary shrink-0">
                              #{ch.chunk_index + 1}
                            </span>
                            <span className="truncate font-medium text-foreground/90">
                              {ch.section_title || "正文"}
                            </span>
                          </div>
                          <div className="flex items-center gap-1.5 shrink-0">
                            {ch.page_no && (
                              <Badge variant="outline" className="font-mono text-[10px]">
                                P.{ch.page_no}
                              </Badge>
                            )}
                            {ch.meta?.has_table && (
                              <Badge variant="info" className="text-[10px] gap-0.5">
                                <Table2 className="h-2.5 w-2.5" />
                                表格
                              </Badge>
                            )}
                            {ch.meta?.has_code && (
                              <Badge variant="secondary" className="text-[10px] gap-0.5">
                                <Code2 className="h-2.5 w-2.5" />
                                代码
                              </Badge>
                            )}
                            <Badge
                              variant={
                                ch.embedding_status === "ready"
                                  ? "success"
                                  : ch.embedding_status === "failed"
                                    ? "destructive"
                                    : "secondary"
                              }
                              className="text-[10px]"
                            >
                              {ch.char_count} 字
                            </Badge>
                          </div>
                        </div>
                        <div className="p-3.5 markdown-body text-xs">
                          <ReactMarkdown remarkPlugins={[remarkGfm]}>
                            {ch.content}
                          </ReactMarkdown>
                        </div>
                      </div>
                    );
                  })
                )}
              </TabsContent>

              {/* Tab 2: 归档 Markdown 全文 */}
              <TabsContent value="markdown" className="flex-1 overflow-y-auto p-5 space-y-3">
                <div className="flex items-center justify-between">
                  <span className="text-xs text-muted-foreground">
                    解析器还原的规范阅读顺序 Markdown 归档文本
                  </span>
                  <div className="flex items-center gap-1.5">
                    <Button
                      size="xs"
                      variant="outline"
                      onClick={() => setRawSourceMode((m) => !m)}
                    >
                      {rawSourceMode ? "渲染预览" : "查看源码"}
                    </Button>
                    {doc.raw_markdown && (
                      <Button
                        size="xs"
                        variant="outline"
                        onClick={() => {
                          navigator.clipboard.writeText(doc.raw_markdown || "");
                          toast.success("已复制全文 Markdown");
                        }}
                      >
                        <Copy className="h-3 w-3" />
                        复制
                      </Button>
                    )}
                  </div>
                </div>
                {doc.raw_markdown ? (
                  rawSourceMode ? (
                    <pre className="rounded-xl border border-border bg-muted/25 p-4 font-mono text-xs whitespace-pre-wrap leading-relaxed">
                      {doc.raw_markdown}
                    </pre>
                  ) : (
                    <div className="rounded-xl border border-border bg-card p-5 markdown-body text-xs">
                      <ReactMarkdown remarkPlugins={[remarkGfm]}>
                        {doc.raw_markdown}
                      </ReactMarkdown>
                    </div>
                  )
                ) : (
                  <EmptyState
                    icon={<FileText className="h-7 w-7" />}
                    title="暂无归档正文"
                    description="请等待文档解析完成后查看。"
                  />
                )}
              </TabsContent>

              {/* Tab 3: 挂载本体对象 */}
              <TabsContent value="links" className="flex-1 overflow-y-auto p-5 space-y-4">
                <div className="rounded-xl border border-border bg-muted/15 p-3.5 space-y-2.5">
                  <div className="text-xs font-medium">新增挂载本体实例</div>
                  <div className="grid grid-cols-12 gap-2">
                    <div className="col-span-7">
                      <Combobox
                        value={bindObjId}
                        onValueChange={setBindObjId}
                        options={objectOptions}
                        placeholder="选择产品 / 版本 / 需求等本体实例..."
                        searchPlaceholder="输入名称或类型筛选..."
                      />
                    </div>
                    <div className="col-span-3">
                      <SelectField
                        value={bindRelation}
                        onValueChange={(v) => setBindRelation(v as DocLinkRelation)}
                        options={(Object.keys(DOC_RELATION_LABELS) as DocLinkRelation[]).map(
                          (k) => ({ value: k, label: DOC_RELATION_LABELS[k] })
                        )}
                      />
                    </div>
                    <div className="col-span-2">
                      <Button
                        size="sm"
                        className="w-full h-9"
                        onClick={handleBind}
                        disabled={!bindObjId || binding}
                      >
                        <Plus className="h-3.5 w-3.5" />
                        挂载
                      </Button>
                    </div>
                  </div>
                </div>

                {doc.links.length === 0 ? (
                  <EmptyState
                    icon={<Link2 className="h-7 w-7" />}
                    title="尚未挂载到任何本体对象"
                    description="挂载到产品、迭代版本或需求实例后，AI Agent 与流程编排可沿本体图谱作用域精准召回本文档。"
                  />
                ) : (
                  <div className="rounded-xl border border-border divide-y divide-border/70">
                    {doc.links.map((lk) => (
                      <div
                        key={lk.object_id}
                        className="flex items-center justify-between gap-3 px-4 py-3 text-xs"
                      >
                        <div className="min-w-0">
                          <div className="flex items-center gap-2">
                            <Badge variant="outline">
                              {lk.object_type_name || lk.object_type_code || "对象"}
                            </Badge>
                            <span className="font-medium text-foreground truncate">
                              {lk.object_label || lk.object_id}
                            </span>
                            <Badge variant="secondary" className="text-[10px]">
                              {DOC_RELATION_LABELS[lk.relation as DocLinkRelation] || lk.relation}
                            </Badge>
                          </div>
                          <div className="font-mono text-[10px] text-muted-foreground mt-1">
                            {lk.object_id}
                          </div>
                        </div>
                        <Button
                          size="xs"
                          variant="ghost"
                          className="text-muted-foreground hover:text-destructive shrink-0"
                          onClick={() => handleUnbind(lk.object_id)}
                        >
                          <Unlink className="h-3.5 w-3.5" />
                          解绑
                        </Button>
                      </div>
                    ))}
                  </div>
                )}
              </TabsContent>
            </Tabs>
          </>
        ) : null}
      </DialogContent>
    </Dialog>
  );
}
