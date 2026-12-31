import {
  ChevronDown,
  ChevronRight,
  ExternalLink,
  GitBranch,
  Info,
  Loader2,
  Search,
  Sparkles,
} from "lucide-react";
import { useEffect, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { ApiError } from "@/api/client";
import { knowledgeApi } from "@/api/knowledge";
import { ontologyApi } from "@/api/ontology";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Combobox, type ComboboxOption } from "@/components/ui/combobox";
import { EmptyState } from "@/components/ui/empty-state";
import { Input, Label } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { cn } from "@/lib/utils";
import { toast } from "@/stores/toastStore";
import {
  DOC_TYPE_LABELS,
  type DocType,
  type KnowledgeSearchHitOut,
  type KnowledgeSearchMode,
  type KnowledgeSearchOut,
} from "@/types/knowledge";

interface KnowledgeSearchWorkbenchProps {
  onOpenChunk: (docId: string, chunkIndex: number) => void;
}

function SearchHitCard({
  hit,
  rank,
  onOpenChunk,
}: {
  hit: KnowledgeSearchHitOut;
  rank: number;
  onOpenChunk: (docId: string, chunkIndex: number) => void;
}) {
  const [showNeighbors, setShowNeighbors] = useState(false);
  const hasNeighbors = Boolean(hit.prev_context || hit.next_context);

  return (
    <Card className="overflow-hidden border-border">
      {/* 顶部标题 + 评分明细 */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border/70 bg-muted/25 px-4 py-2.5 text-xs">
        <div className="flex items-center gap-2 min-w-0 flex-wrap">
          <span className="inline-flex h-5 w-5 items-center justify-center rounded-md bg-primary/15 text-primary font-mono text-[11px] font-semibold shrink-0">
            {rank}
          </span>
          <span className="font-semibold text-foreground truncate max-w-[280px]">
            {hit.document_title}
          </span>
          <Badge variant="outline" className="text-[10px]">
            {DOC_TYPE_LABELS[hit.doc_type] || hit.doc_type}
          </Badge>
          {hit.section_title && (
            <span className="text-[11px] text-muted-foreground truncate max-w-[340px]">
              · {hit.section_title}
            </span>
          )}
          {hit.page_no && (
            <Badge variant="secondary" className="font-mono text-[10px]">
              P.{hit.page_no}
            </Badge>
          )}
        </div>

        <div className="flex items-center gap-1.5 flex-wrap shrink-0">
          {hit.matched_channels.includes("vector") && (
            <Badge variant="info" className="font-mono text-[10px]">
              语义 {hit.vector_score !== null ? (hit.vector_score * 100).toFixed(1) : "-"}%
            </Badge>
          )}
          {hit.matched_channels.includes("keyword") && (
            <Badge variant="warning" className="font-mono text-[10px]">
              词法 {hit.keyword_score !== null ? (hit.keyword_score * 100).toFixed(1) : "-"}%
            </Badge>
          )}
          {hit.rerank_score !== null ? (
            <Badge variant="success" className="font-mono text-[10px]">
              精排 {(hit.rerank_score * 100).toFixed(1)}%
            </Badge>
          ) : hit.rrf_score !== null ? (
            <Badge variant="success" className="font-mono text-[10px]">
              RRF {(hit.rrf_score * 100).toFixed(1)}%
            </Badge>
          ) : (
            <Badge variant="success" className="font-mono text-[10px]">
              得分 {(hit.score * 100).toFixed(1)}%
            </Badge>
          )}

          <Button
            size="xs"
            variant="ghost"
            className="h-6 px-2 text-[11px]"
            onClick={() => onOpenChunk(hit.document_id, hit.chunk_index)}
          >
            <ExternalLink className="h-3 w-3" />
            原块 #{hit.chunk_index + 1}
          </Button>
        </div>
      </div>

      {/* 命中主内容 */}
      <div className="p-4 space-y-3">
        <div className="markdown-body text-xs">
          <ReactMarkdown remarkPlugins={[remarkGfm]}>{hit.content}</ReactMarkdown>
        </div>

        {/* 可展开的同章节前后相邻上下文 */}
        {hasNeighbors && (
          <div className="rounded-lg border border-border/80 bg-muted/20 overflow-hidden">
            <button
              type="button"
              onClick={() => setShowNeighbors((s) => !s)}
              className="w-full flex items-center justify-between px-3 py-1.5 text-[11px] font-medium text-muted-foreground hover:bg-muted/40 transition-colors"
            >
              <span>
                已自动补齐同章节相邻上下文（
                {[hit.prev_context ? "上文" : null, hit.next_context ? "下文" : null]
                  .filter(Boolean)
                  .join(" + ")}
                ）
              </span>
              {showNeighbors ? (
                <ChevronDown className="h-3.5 w-3.5" />
              ) : (
                <ChevronRight className="h-3.5 w-3.5" />
              )}
            </button>
            {showNeighbors && (
              <div className="border-t border-border/70 p-3 space-y-2.5 text-[11px]">
                {hit.prev_context && (
                  <div className="space-y-1">
                    <div className="font-mono text-[10px] text-muted-foreground uppercase">
                      ▲ 前置相邻块
                    </div>
                    <div className="rounded bg-background/80 p-2.5 markdown-body text-xs opacity-85">
                      <ReactMarkdown remarkPlugins={[remarkGfm]}>
                        {hit.prev_context}
                      </ReactMarkdown>
                    </div>
                  </div>
                )}
                {hit.next_context && (
                  <div className="space-y-1">
                    <div className="font-mono text-[10px] text-muted-foreground uppercase">
                      ▼ 后续相邻块
                    </div>
                    <div className="rounded bg-background/80 p-2.5 markdown-body text-xs opacity-85">
                      <ReactMarkdown remarkPlugins={[remarkGfm]}>
                        {hit.next_context}
                      </ReactMarkdown>
                    </div>
                  </div>
                )}
              </div>
            )}
          </div>
        )}
      </div>
    </Card>
  );
}

export function KnowledgeSearchWorkbench({
  onOpenChunk,
}: KnowledgeSearchWorkbenchProps) {
  const [query, setQuery] = useState("");
  const [searchMode, setSearchMode] = useState<KnowledgeSearchMode>("hybrid");
  const [rewriteQuery, setRewriteQuery] = useState(false);
  const [useRerank, setUseRerank] = useState(false);
  const [neighborWindow, setNeighborWindow] = useState("1");
  const [topK, setTopK] = useState("6");
  const [selectedDocTypes, setSelectedDocTypes] = useState<DocType[]>([]);

  const [scopeObjectId, setScopeObjectId] = useState("");
  const [expandDepth, setExpandDepth] = useState("1");
  const [objectOptions, setObjectOptions] = useState<ComboboxOption[]>([]);

  const [searching, setSearching] = useState(false);
  const [result, setResult] = useState<KnowledgeSearchOut | null>(null);

  useEffect(() => {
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
  }, []);

  const toggleDocType = (dt: DocType) => {
    setSelectedDocTypes((prev) =>
      prev.includes(dt) ? prev.filter((x) => x !== dt) : [...prev, dt]
    );
  };

  const handleSearch = async () => {
    if (!query.trim()) {
      toast.error("请输入检索问题或关键词");
      return;
    }
    setSearching(true);
    try {
      const res = await knowledgeApi.search({
        query: query.trim(),
        search_mode: searchMode,
        rewrite_query: rewriteQuery,
        use_rerank: useRerank,
        neighbor_window: Number(neighborWindow) || 0,
        object_ids: scopeObjectId ? [scopeObjectId] : null,
        expand_depth: scopeObjectId ? Number(expandDepth) || 0 : 0,
        doc_types: selectedDocTypes.length > 0 ? selectedDocTypes : null,
        top_k: Number(topK) || 6,
      });
      setResult(res);
    } catch (err) {
      toast.error("知识检索失败", err instanceof ApiError ? err.message : String(err));
    } finally {
      setSearching(false);
    }
  };

  return (
    <div className="flex h-full flex-col overflow-hidden">
      {/* 检索配置控制台 */}
      <div className="border-b border-border bg-card/50 p-4 space-y-3 shrink-0">
        <div className="flex items-center gap-2">
          <div className="relative flex-1">
            <Search className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-muted-foreground" />
            <Input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && handleSearch()}
              placeholder="输入自然语言问题或精确错误码 / 接口路径（如：ERR_DUP_409 重复退款如何处理？）"
              className="pl-9 h-9 text-xs"
            />
          </div>
          <Button size="sm" className="h-9 px-4" onClick={handleSearch} disabled={searching}>
            {searching ? (
              <>
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                检索中...
              </>
            ) : (
              <>
                <Sparkles className="h-3.5 w-3.5" />
                执行召回测试
              </>
            )}
          </Button>
        </div>

        {/* 策略开关 + 参数条 */}
        <div className="grid grid-cols-12 gap-3 items-end">
          <div className="col-span-3 space-y-1">
            <Label className="text-[11px]">召回通道</Label>
            <SelectField
              className="h-8 text-xs"
              value={searchMode}
              onValueChange={(v) => setSearchMode(v as KnowledgeSearchMode)}
              options={[
                { value: "hybrid", label: "双路混合 (向量 + 关键词 RRF)" },
                { value: "vector", label: "纯语义向量 (pgvector)" },
                { value: "keyword", label: "纯关键词 (PG Trigram)" },
              ]}
            />
          </div>

          <div className="col-span-4 space-y-1">
            <Label className="text-[11px] flex items-center gap-1">
              <GitBranch className="h-3 w-3 text-primary" />
              本体图谱作用域（可选）
            </Label>
            <Combobox
              value={scopeObjectId}
              onValueChange={setScopeObjectId}
              options={objectOptions}
              clearable
              placeholder="全局租户知识库"
              searchPlaceholder="搜索产品 / 版本 / 需求..."
              className="h-8 text-xs"
            />
          </div>

          <div className="col-span-2 space-y-1">
            <Label className="text-[11px]">图谱穿透跳数</Label>
            <SelectField
              className="h-8 text-xs"
              disabled={!scopeObjectId}
              value={expandDepth}
              onValueChange={setExpandDepth}
              options={[
                { value: "0", label: "0 跳（仅本对象）" },
                { value: "1", label: "1 跳关联实体" },
                { value: "2", label: "2 跳关联实体" },
                { value: "3", label: "3 跳关联实体" },
              ]}
            />
          </div>

          <div className="col-span-2 space-y-1">
            <Label className="text-[11px]">相邻上下文</Label>
            <SelectField
              className="h-8 text-xs"
              value={neighborWindow}
              onValueChange={setNeighborWindow}
              options={[
                { value: "0", label: "不扩展" },
                { value: "1", label: "前后各 1 块" },
                { value: "2", label: "前后各 2 块" },
              ]}
            />
          </div>

          <div className="col-span-1 space-y-1">
            <Label className="text-[11px]">Top-K</Label>
            <SelectField
              className="h-8 text-xs font-mono"
              value={topK}
              onValueChange={setTopK}
              options={[
                { value: "4", label: "4" },
                { value: "6", label: "6" },
                { value: "8", label: "8" },
                { value: "12", label: "12" },
              ]}
            />
          </div>
        </div>

        {/* 提问重写 / Rerank / 文档类型过滤 */}
        <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
          <div className="flex flex-wrap items-center gap-4 text-xs">
            <label className="flex items-center gap-2 cursor-pointer">
              <Switch checked={rewriteQuery} onCheckedChange={setRewriteQuery} />
              <span className="text-foreground/90">DeepSeek 提问重写</span>
            </label>
            <label className="flex items-center gap-2 cursor-pointer">
              <Switch checked={useRerank} onCheckedChange={setUseRerank} />
              <span className="text-foreground/90">百炼 Rerank 精排</span>
            </label>
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            <span className="text-[11px] text-muted-foreground mr-1">分类过滤：</span>
            {(Object.keys(DOC_TYPE_LABELS) as DocType[]).map((dt) => {
              const active = selectedDocTypes.includes(dt);
              return (
                <button
                  key={dt}
                  type="button"
                  onClick={() => toggleDocType(dt)}
                  className={cn(
                    "rounded-full border px-2.5 py-0.5 text-[11px] transition-colors",
                    active
                      ? "border-primary bg-primary/10 text-primary font-medium"
                      : "border-border text-muted-foreground hover:bg-accent"
                  )}
                >
                  {DOC_TYPE_LABELS[dt]}
                </button>
              );
            })}
          </div>
        </div>
      </div>

      {/* 结果与召回诊断区 */}
      <div className="flex-1 overflow-y-auto p-5 space-y-4">
        {!result ? (
          <EmptyState
            icon={<Search className="h-8 w-8" />}
            title="RAG 混合召回调试台"
            description="支持验证双路混合召回（pgvector 语义 + PG 关键词/Trigram）RRF 融合、DeepSeek 提问重写、可选百炼精排与本体图谱作用域穿透效果。"
          />
        ) : (
          <>
            {/* 诊断条 */}
            <div className="rounded-xl border border-border bg-muted/25 px-4 py-3 text-xs space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge variant="default">命中 {result.hits.length} 条分块</Badge>
                  <Badge variant="outline" className="font-mono">
                    mode: {result.search_mode}
                  </Badge>
                  {result.scoped_document_count !== null && (
                    <Badge variant="info">
                      图谱穿透 {result.scoped_object_ids.length} 个本体对象 →{" "}
                      {result.scoped_document_count} 篇候选文档
                    </Badge>
                  )}
                  {result.rerank_applied && (
                    <Badge variant="success">已应用 Rerank 精排</Badge>
                  )}
                </div>
                {result.rerank_note && (
                  <span className="inline-flex items-center gap-1 text-[11px] text-amber-600 dark:text-amber-400">
                    <Info className="h-3.5 w-3.5 shrink-0" />
                    {result.rerank_note}
                  </span>
                )}
              </div>

              {(result.rewritten_query || result.extracted_keywords.length > 0) && (
                <div className="flex flex-wrap items-center gap-2 pt-1 border-t border-border/60 text-[11px]">
                  {result.rewritten_query && (
                    <span className="text-muted-foreground">
                      改写语义问句：
                      <strong className="text-foreground font-medium">
                        {result.rewritten_query}
                      </strong>
                    </span>
                  )}
                  {result.extracted_keywords.length > 0 && (
                    <div className="flex items-center gap-1 flex-wrap">
                      <span className="text-muted-foreground">词法关键词：</span>
                      {result.extracted_keywords.map((kw) => (
                        <Badge key={kw} variant="secondary" className="font-mono text-[10px]">
                          {kw}
                        </Badge>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </div>

            {result.hits.length === 0 ? (
              <EmptyState
                icon={<Search className="h-7 w-7" />}
                title="未召回匹配的知识分块"
                description="可尝试放宽图谱作用域、增大 expand_depth 跳数，或开启「DeepSeek 提问重写」。"
              />
            ) : (
              <div className="space-y-3">
                {result.hits.map((hit, idx) => (
                  <SearchHitCard
                    key={hit.chunk_id}
                    hit={hit}
                    rank={idx + 1}
                    onOpenChunk={onOpenChunk}
                  />
                ))}
              </div>
            )}
          </>
        )}
      </div>
    </div>
  );
}
