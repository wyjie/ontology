import {
  BookOpen,
  Eye,
  FileCode2,
  FileText,
  Layers,
  Link2,
  Loader2,
  RefreshCw,
  Search,
  Sparkles,
  Trash2,
  Upload,
} from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { ApiError } from "@/api/client";
import { knowledgeApi } from "@/api/knowledge";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { Input } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { cn, formatDateTime } from "@/lib/utils";
import { confirm } from "@/stores/confirmStore";
import { toast } from "@/stores/toastStore";
import {
  DOC_STATUS_LABELS,
  DOC_TYPE_LABELS,
  type DocStatus,
  type DocType,
  type KnowledgeDocumentOut,
} from "@/types/knowledge";
import { DocumentDetailDrawer } from "./DocumentDetailDrawer";
import { KnowledgeSearchWorkbench } from "./KnowledgeSearchWorkbench";
import { MarkdownEditorModal } from "./MarkdownEditorModal";
import { UploadDocumentModal } from "./UploadDocumentModal";

export function KnowledgePage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const [tab, setTab] = useState("docs");

  const [docs, setDocs] = useState<KnowledgeDocumentOut[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);

  const [filterType, setFilterType] = useState<string>("__all__");
  const [filterStatus, setFilterStatus] = useState<string>("__all__");
  const [keyword, setKeyword] = useState("");

  const [uploadOpen, setUploadOpen] = useState(false);
  const [mdModalOpen, setMdModalOpen] = useState(false);
  const [editingMdDoc, setEditingMdDoc] = useState<KnowledgeDocumentOut | null>(null);

  const [activeDocId, setActiveDocId] = useState<string | null>(null);
  const [highlightChunk, setHighlightChunk] = useState<number | null>(null);

  const loadDocs = useCallback(
    async (silent = false) => {
      if (!silent) setLoading(true);
      try {
        const res = await knowledgeApi.listDocuments({
          doc_type: filterType === "__all__" ? "" : (filterType as DocType),
          status: filterStatus === "__all__" ? "" : (filterStatus as DocStatus),
          keyword: keyword.trim() || undefined,
          page: 1,
          page_size: 60,
        });
        setDocs(res.items);
        setTotal(res.total);
      } catch (err) {
        if (!silent) {
          toast.error("加载知识库失败", err instanceof ApiError ? err.message : String(err));
        }
      } finally {
        if (!silent) setLoading(false);
      }
    },
    [filterType, filterStatus, keyword]
  );

  useEffect(() => {
    loadDocs();
  }, [loadDocs]);

  // 处理来自 AI 对话角标的深链 ?docId=...&chunkIndex=...
  useEffect(() => {
    const paramDocId = searchParams.get("docId");
    const paramChunk = searchParams.get("chunkIndex");
    if (paramDocId) {
      setActiveDocId(paramDocId);
      setHighlightChunk(paramChunk !== null ? Number(paramChunk) : null);
    }
  }, [searchParams]);

  // 存在解析/向量化中的文档时，每 2 秒自动静默轮询刷新进度
  useEffect(() => {
    const hasInFlight = docs.some((d) =>
      ["queued", "parsing", "embedding"].includes(d.status)
    );
    if (!hasInFlight) return;
    const timer = window.setInterval(() => {
      loadDocs(true);
    }, 2000);
    return () => window.clearInterval(timer);
  }, [docs, loadDocs]);

  const handleCloseDrawer = () => {
    setActiveDocId(null);
    setHighlightChunk(null);
    if (searchParams.has("docId") || searchParams.has("chunkIndex")) {
      setSearchParams({}, { replace: true });
    }
  };

  const handleDelete = async (doc: KnowledgeDocumentOut) => {
    const ok = await confirm({
      title: `删除文档「${doc.title}」？`,
      description: "将同步清理全部分块向量、本体对象挂载及存储原件。",
      confirmText: "确认删除",
      variant: "destructive",
    });
    if (!ok) return;
    try {
      await knowledgeApi.deleteDocument(doc.id);
      toast.success("文档已删除");
      loadDocs();
    } catch (err) {
      toast.error("删除失败", err instanceof ApiError ? err.message : String(err));
    }
  };

  const handleReparse = async (doc: KnowledgeDocumentOut) => {
    try {
      await knowledgeApi.reparseDocument(doc.id);
      toast.success("已重新入队解析", doc.title);
      loadDocs(true);
    } catch (err) {
      toast.error("重新解析失败", err instanceof ApiError ? err.message : String(err));
    }
  };

  const statusBadgeVariant = (status: DocStatus) => {
    if (status === "ready") return "success";
    if (status === "failed") return "destructive";
    return "warning";
  };

  return (
    <Tabs
      value={tab}
      onValueChange={setTab}
      className="flex h-full flex-col overflow-hidden"
    >
      {/* 顶部页签与快捷创建栏 */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border bg-card/50 px-5 py-2 shrink-0">
        <TabsList>
          <TabsTrigger value="docs">
            <BookOpen className="h-3.5 w-3.5" />
            知识文档库 ({total})
          </TabsTrigger>
          <TabsTrigger value="search">
            <Sparkles className="h-3.5 w-3.5" />
            RAG 召回调试台
          </TabsTrigger>
        </TabsList>

        <div className="flex items-center gap-2">
          <Button
            size="sm"
            variant="outline"
            onClick={() => {
              setEditingMdDoc(null);
              setMdModalOpen(true);
            }}
          >
            <FileCode2 className="h-3.5 w-3.5" />
            在线写 Markdown
          </Button>
          <Button size="sm" onClick={() => setUploadOpen(true)}>
            <Upload className="h-3.5 w-3.5" />
            上传文档
          </Button>
        </div>
      </div>

      {/* Tab 1: 知识文档库 */}
      <TabsContent value="docs" className="flex-1 flex flex-col overflow-hidden">
        {/* 过滤工具条 */}
        <div className="flex flex-wrap items-center gap-2.5 border-b border-border bg-background/60 px-5 py-2.5 shrink-0">
          <div className="relative flex-1 min-w-[220px] max-w-sm">
            <Search className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-muted-foreground" />
            <Input
              value={keyword}
              onChange={(e) => setKeyword(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && loadDocs()}
              placeholder="按文档标题或文件名搜索..."
              className="pl-8 h-8 text-xs"
            />
          </div>
          <div className="w-40">
            <SelectField
              className="h-8 text-xs"
              value={filterType}
              onValueChange={setFilterType}
              options={[
                { value: "__all__", label: "全部分类" },
                ...(Object.keys(DOC_TYPE_LABELS) as DocType[]).map((k) => ({
                  value: k,
                  label: DOC_TYPE_LABELS[k],
                })),
              ]}
            />
          </div>
          <div className="w-36">
            <SelectField
              className="h-8 text-xs"
              value={filterStatus}
              onValueChange={setFilterStatus}
              options={[
                { value: "__all__", label: "全部状态" },
                ...(Object.keys(DOC_STATUS_LABELS) as DocStatus[]).map((k) => ({
                  value: k,
                  label: DOC_STATUS_LABELS[k],
                })),
              ]}
            />
          </div>
          <Button size="xs" variant="outline" className="h-8" onClick={() => loadDocs()}>
            <RefreshCw className={cn("h-3 w-3", loading && "animate-spin")} />
            刷新
          </Button>
        </div>

        {/* 文档卡片列表 */}
        <div className="flex-1 overflow-y-auto p-5">
          {loading && docs.length === 0 ? (
            <div className="flex h-48 items-center justify-center gap-2 text-xs text-muted-foreground">
              <Loader2 className="h-4 w-4 animate-spin text-primary" />
              正在加载租户知识库...
            </div>
          ) : docs.length === 0 ? (
            <EmptyState
              icon={<BookOpen className="h-8 w-8" />}
              title="知识库暂无文档"
              description="支持上传 MD / TXT / DOCX / PDF 或在线撰写结构化 PRD 与测试报告，并可多对多挂载到产品、版本、需求等本体实例。"
              action={
                <div className="flex items-center gap-2">
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => {
                      setEditingMdDoc(null);
                      setMdModalOpen(true);
                    }}
                  >
                    <FileCode2 className="h-3.5 w-3.5" />
                    在线新建 Markdown
                  </Button>
                  <Button size="sm" onClick={() => setUploadOpen(true)}>
                    <Upload className="h-3.5 w-3.5" />
                    上传文档
                  </Button>
                </div>
              }
            />
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
              {docs.map((doc) => (
                <Card
                  key={doc.id}
                  className="flex flex-col p-4 hover:border-primary/40 transition-colors"
                >
                  {/* 顶部状态与格式 */}
                  <div className="flex items-start justify-between gap-2">
                    <div className="flex items-center gap-1.5 flex-wrap">
                      <Badge variant="default" className="text-[10px]">
                        {DOC_TYPE_LABELS[doc.doc_type] || doc.doc_type}
                      </Badge>
                      <Badge variant={statusBadgeVariant(doc.status)} className="text-[10px]">
                        {["queued", "parsing", "embedding"].includes(doc.status) && (
                          <Loader2 className="h-2.5 w-2.5 animate-spin mr-1" />
                        )}
                        {DOC_STATUS_LABELS[doc.status] || doc.status}
                      </Badge>
                    </div>
                    <Badge variant="outline" className="font-mono text-[10px] shrink-0">
                      .{doc.file_ext}
                    </Badge>
                  </div>

                  {/* 标题与元信息 */}
                  <div className="mt-2.5 mb-3 space-y-2 flex-1">
                    <button
                      type="button"
                      onClick={() => {
                        setActiveDocId(doc.id);
                        setHighlightChunk(null);
                      }}
                      className="text-left text-sm font-semibold text-foreground hover:text-primary transition-colors line-clamp-2"
                    >
                      {doc.title}
                    </button>

                    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-muted-foreground">
                      <span className="inline-flex items-center gap-1">
                        <Layers className="h-3 w-3" />
                        {doc.chunk_count} 个有序分块
                      </span>
                      <span className="inline-flex items-center gap-1 font-mono">
                        <FileText className="h-3 w-3" />
                        {(doc.file_size / 1024).toFixed(1)} KB
                      </span>
                      <span>{formatDateTime(doc.updated_at)}</span>
                    </div>

                    {/* 已挂载的本体实例 */}
                    {doc.links.length > 0 && (
                      <div className="flex flex-wrap items-center gap-1 pt-0.5">
                        <Link2 className="h-3 w-3 text-primary shrink-0" />
                        {doc.links.slice(0, 3).map((lk) => (
                          <Badge
                            key={lk.object_id}
                            variant="info"
                            className="text-[10px] max-w-[160px] truncate"
                          >
                            {lk.object_type_name ? `${lk.object_type_name}: ` : ""}
                            {lk.object_label || lk.object_id.slice(0, 8)}
                          </Badge>
                        ))}
                        {doc.links.length > 3 && (
                          <span className="text-[10px] text-muted-foreground">
                            +{doc.links.length - 3}
                          </span>
                        )}
                      </div>
                    )}

                    {/* 标签 */}
                    {doc.tags.length > 0 && (
                      <div className="flex flex-wrap gap-1">
                        {doc.tags.map((tag) => (
                          <Badge key={tag} variant="secondary" className="text-[10px]">
                            #{tag}
                          </Badge>
                        ))}
                      </div>
                    )}

                    {doc.error_message && (
                      <div className="rounded-md bg-rose-500/10 border border-rose-500/25 px-2.5 py-1.5 text-[11px] text-rose-600 dark:text-rose-300 line-clamp-2">
                        {doc.error_message}
                      </div>
                    )}
                  </div>

                  {/* 底部操作条固定对齐 */}
                  <div className="mt-auto pt-3 border-t border-border flex items-center justify-between gap-2">
                    <span className="font-mono text-[10px] text-muted-foreground">
                      {doc.storage_backend === "oss" ? "Aliyun OSS" : "本地存储"}
                    </span>
                    <div className="flex items-center gap-1">
                      <Button
                        size="xs"
                        variant="outline"
                        onClick={() => {
                          setActiveDocId(doc.id);
                          setHighlightChunk(null);
                        }}
                      >
                        <Eye className="h-3 w-3" />
                        分块与挂载
                      </Button>
                      <Button
                        size="icon"
                        variant="ghost"
                        className="h-7 w-7 text-muted-foreground hover:text-primary"
                        onClick={() => handleReparse(doc)}
                        title="重新解析向量化"
                      >
                        <RefreshCw className="h-3.5 w-3.5" />
                      </Button>
                      <Button
                        size="icon"
                        variant="ghost"
                        className="h-7 w-7 text-muted-foreground hover:text-destructive"
                        onClick={() => handleDelete(doc)}
                        title="删除文档"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </Button>
                    </div>
                  </div>
                </Card>
              ))}
            </div>
          )}
        </div>
      </TabsContent>

      {/* Tab 2: RAG 混合召回调试台 */}
      <TabsContent value="search" className="flex-1 overflow-hidden">
        <KnowledgeSearchWorkbench
          onOpenChunk={(docId, chunkIndex) => {
            setActiveDocId(docId);
            setHighlightChunk(chunkIndex);
          }}
        />
      </TabsContent>

      {/* 弹窗与侧滑抽屉 */}
      <UploadDocumentModal
        open={uploadOpen}
        onOpenChange={setUploadOpen}
        onSuccess={() => loadDocs(true)}
      />

      <MarkdownEditorModal
        open={mdModalOpen}
        onOpenChange={setMdModalOpen}
        editingDoc={editingMdDoc}
        onSuccess={(saved) => {
          loadDocs(true);
          if (activeDocId === saved.id) {
            setActiveDocId(null);
            setTimeout(() => setActiveDocId(saved.id), 60);
          }
        }}
      />

      <DocumentDetailDrawer
        docId={activeDocId}
        highlightChunkIndex={highlightChunk}
        onClose={handleCloseDrawer}
        onUpdated={() => loadDocs(true)}
        onEditMarkdown={(doc) => {
          setEditingMdDoc(doc);
          setMdModalOpen(true);
        }}
      />
    </Tabs>
  );
}
