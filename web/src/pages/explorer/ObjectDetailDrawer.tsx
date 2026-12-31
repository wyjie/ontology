import {
  ArrowLeftRight,
  BookOpen,
  CheckCircle2,
  Clock,
  Edit3,
  ExternalLink,
  Eye,
  FileCode2,
  Link2,
  Loader2,
  Network,
  Plus,
  Trash2,
  Unlink,
  Upload,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { ApiError } from "@/api/client";
import { knowledgeApi } from "@/api/knowledge";
import { ontologyApi } from "@/api/ontology";
import { DynamicPropertyForm } from "@/components/ontology/DynamicPropertyForm";
import { InstanceSubgraph } from "@/components/ontology/InstanceSubgraph";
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
import { Label } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  CHECKERBOARD_BG_STYLE,
  extractPrimaryImageUrl,
  isImageUrlValue,
} from "@/lib/media";
import { formatDateTime, formatPropertyValue } from "@/lib/utils";
import { DocumentDetailDrawer } from "@/pages/knowledge/DocumentDetailDrawer";
import { MarkdownEditorModal } from "@/pages/knowledge/MarkdownEditorModal";
import { UploadDocumentModal } from "@/pages/knowledge/UploadDocumentModal";
import { confirm } from "@/stores/confirmStore";
import { toast } from "@/stores/toastStore";
import {
  DOC_RELATION_LABELS,
  DOC_STATUS_LABELS,
  DOC_TYPE_LABELS,
  type DocLinkRelation,
  type KnowledgeDocumentOut,
} from "@/types/knowledge";
import type {
  EventOut,
  GraphDirection,
  GraphOut,
  LinkOut,
  LinkTypeOut,
  ObjectOut,
  ObjectTypeOut,
} from "@/types/ontology";

interface ObjectDetailDrawerProps {
  object: ObjectOut | null;
  objectTypes: ObjectTypeOut[];
  linkTypes: LinkTypeOut[];
  isAdmin: boolean;
  onClose: () => void;
  onEdit: (obj: ObjectOut) => void;
  onDelete: (obj: ObjectOut) => Promise<void>;
  onSelectObject: (obj: ObjectOut) => void;
  onObjectUpdated?: (obj: ObjectOut) => void;
}

export function ObjectDetailDrawer({
  object,
  objectTypes,
  linkTypes,
  isAdmin,
  onClose,
  onEdit,
  onDelete,
  onSelectObject,
  onObjectUpdated,
}: ObjectDetailDrawerProps) {
  const [tab, setTab] = useState("props");
  const [transitioningState, setTransitioningState] = useState<string | null>(null);

  // 图谱状态
  const [graphDepth, setGraphDepth] = useState(2);
  const [graphDirection, setGraphDirection] = useState<GraphDirection>("both");
  const [graph, setGraph] = useState<GraphOut | null>(null);
  const [graphLoading, setGraphLoading] = useState(false);

  // 关系管理状态
  const [links, setLinks] = useState<LinkOut[]>([]);
  const [linksLoading, setLinksLoading] = useState(false);
  const [peerMap, setPeerMap] = useState<Map<string, ObjectOut>>(new Map());
  const [addingLink, setAddingLink] = useState(false);
  const [selectedLinkTypeCode, setSelectedLinkTypeCode] = useState("");
  const [linkRole, setLinkRole] = useState<"source" | "target">("source");
  const [candidatePeers, setCandidatePeers] = useState<ObjectOut[]>([]);
  const [selectedPeerId, setSelectedPeerId] = useState("");
  const [linkPropsValues, setLinkPropsValues] = useState<Record<string, unknown>>({});
  const [linkPropsError, setLinkPropsError] = useState<string | null>(null);
  const [creatingLink, setCreatingLink] = useState(false);

  // 审计事件状态
  const [events, setEvents] = useState<EventOut[]>([]);
  const [eventsLoading, setEventsLoading] = useState(false);

  // 挂载文档状态
  const [mountedDocs, setMountedDocs] = useState<KnowledgeDocumentOut[]>([]);
  const [docsLoading, setDocsLoading] = useState(false);
  const [allDocOptions, setAllDocOptions] = useState<ComboboxOption[]>([]);
  const [bindDocId, setBindDocId] = useState("");
  const [bindDocRelation, setBindDocRelation] = useState<DocLinkRelation>("primary");
  const [bindingDoc, setBindingDoc] = useState(false);
  const [uploadDocOpen, setUploadDocOpen] = useState(false);
  const [createMdOpen, setCreateMdOpen] = useState(false);
  const [previewDocId, setPreviewDocId] = useState<string | null>(null);

  const otMap = useMemo(
    () => new Map(objectTypes.map((o) => [o.id, o])),
    [objectTypes]
  );
  const ltMap = useMemo(
    () => new Map(linkTypes.map((l) => [l.id, l])),
    [linkTypes]
  );

  const currentType = object ? otMap.get(object.object_type_id) : undefined;
  const headerImageUrl = object ? extractPrimaryImageUrl(object.properties) : null;

  const quickNextStates = useMemo(() => {
    if (!object || !currentType?.state_config || !object.state) return [];
    return currentType.state_config.transitions[object.state] || [];
  }, [object, currentType]);

  const handleQuickStateChange = async (nextState: string) => {
    if (!object || !currentType?.state_config) return;
    setTransitioningState(nextState);
    try {
      const updated = await ontologyApi.updateObject(object.id, {
        properties: { [currentType.state_config.field]: nextState },
        expected_version: object.version,
      });
      toast.success("状态已更新", `${object.title} → ${nextState}`);
      onObjectUpdated?.(updated);
      if (tab === "events") await loadEvents();
    } catch (err) {
      toast.error("状态流转失败", err instanceof ApiError ? err.message : String(err));
    } finally {
      setTransitioningState(null);
    }
  };

  // 当前对象可参与的合法 LinkType
  const applicableLinkTypes = useMemo(() => {
    if (!object) return [];
    const options: { lt: LinkTypeOut; role: "source" | "target"; peerTypeId: string }[] = [];
    for (const lt of linkTypes) {
      if (lt.status !== "active") continue;
      if (lt.source_type_id === object.object_type_id) {
        options.push({ lt, role: "source", peerTypeId: lt.target_type_id });
      }
      if (
        lt.target_type_id === object.object_type_id &&
        lt.source_type_id !== lt.target_type_id
      ) {
        options.push({ lt, role: "target", peerTypeId: lt.source_type_id });
      }
    }
    return options;
  }, [object, linkTypes]);

  const loadGraph = useCallback(async () => {
    if (!object) return;
    setGraphLoading(true);
    try {
      const res = await ontologyApi.querySubgraph(object.id, {
        depth: graphDepth,
        direction: graphDirection,
        max_nodes: 120,
      });
      setGraph(res);
      setPeerMap((prev) => {
        const next = new Map(prev);
        res.nodes.forEach((n) => next.set(n.id, n));
        return next;
      });
    } catch (err) {
      toast.error("加载子图失败", err instanceof ApiError ? err.message : String(err));
    } finally {
      setGraphLoading(false);
    }
  }, [object, graphDepth, graphDirection]);

  const loadLinks = useCallback(async () => {
    if (!object) return;
    setLinksLoading(true);
    try {
      const [outRes, inRes] = await Promise.all([
        ontologyApi.listLinks({ source_object_id: object.id, page: 1, page_size: 100 }),
        ontologyApi.listLinks({ target_object_id: object.id, page: 1, page_size: 100 }),
      ]);
      const merged = new Map<string, LinkOut>();
      [...outRes.items, ...inRes.items].forEach((l) => merged.set(l.id, l));
      setLinks(Array.from(merged.values()));

      // 顺便查询 1 跳子图填充对端节点标题
      const g = await ontologyApi.querySubgraph(object.id, { depth: 1, direction: "both" });
      setPeerMap((prev) => {
        const next = new Map(prev);
        g.nodes.forEach((n) => next.set(n.id, n));
        return next;
      });
    } catch (err) {
      toast.error("加载关联关系失败", err instanceof ApiError ? err.message : String(err));
    } finally {
      setLinksLoading(false);
    }
  }, [object]);

  const loadEvents = useCallback(async () => {
    if (!object) return;
    setEventsLoading(true);
    try {
      const res = await ontologyApi.listEvents({
        object_id: object.id,
        page: 1,
        page_size: 40,
      });
      setEvents(res.items);
    } catch (err) {
      toast.error("加载审计事件失败", err instanceof ApiError ? err.message : String(err));
    } finally {
      setEventsLoading(false);
    }
  }, [object]);

  const loadMountedDocs = useCallback(async () => {
    if (!object) return;
    setDocsLoading(true);
    try {
      const [boundRes, allRes] = await Promise.all([
        knowledgeApi.listDocuments({ object_id: object.id, page: 1, page_size: 50 }),
        knowledgeApi.listDocuments({ page: 1, page_size: 100 }),
      ]);
      setMountedDocs(boundRes.items);
      const boundSet = new Set(boundRes.items.map((d) => d.id));
      setAllDocOptions(
        allRes.items
          .filter((d) => !boundSet.has(d.id))
          .map((d) => ({
            value: d.id,
            label: d.title,
            badge: DOC_TYPE_LABELS[d.doc_type] || d.doc_type,
            subtitle: d.file_name || undefined,
          }))
      );
    } catch (err) {
      toast.error("加载挂载文档失败", err instanceof ApiError ? err.message : String(err));
    } finally {
      setDocsLoading(false);
    }
  }, [object]);

  useEffect(() => {
    if (!object) return;
    if (tab === "graph") loadGraph();
    if (tab === "links") loadLinks();
    if (tab === "docs") loadMountedDocs();
    if (tab === "events") loadEvents();
  }, [object, tab, loadGraph, loadLinks, loadMountedDocs, loadEvents]);

  const handleBindExistingDoc = async () => {
    if (!object || !bindDocId) return;
    setBindingDoc(true);
    try {
      await knowledgeApi.bindLinks(bindDocId, [object.id], bindDocRelation);
      toast.success("文档已挂载至当前对象");
      setBindDocId("");
      await loadMountedDocs();
    } catch (err) {
      toast.error("挂载失败", err instanceof ApiError ? err.message : String(err));
    } finally {
      setBindingDoc(false);
    }
  };

  const handleUnbindDoc = async (docId: string) => {
    if (!object) return;
    try {
      await knowledgeApi.unbindLink(docId, object.id);
      toast.success("已解除文档挂载");
      await loadMountedDocs();
    } catch (err) {
      toast.error("解绑失败", err instanceof ApiError ? err.message : String(err));
    }
  };

  const handleLinkPropsChange = useCallback(
    (vals: Record<string, unknown>, err: string | null) => {
      setLinkPropsValues(vals);
      setLinkPropsError(err);
    },
    []
  );

  const selectedLinkTypeObj = useMemo(
    () => linkTypes.find((lt) => lt.code === selectedLinkTypeCode) || null,
    [linkTypes, selectedLinkTypeCode]
  );

  // 选择新建关系类型时，加载对端候选对象
  const handleSelectLinkOption = async (val: string) => {
    const [code, role] = val.split("::") as [string, "source" | "target"];
    setSelectedLinkTypeCode(code);
    setLinkRole(role);
    setSelectedPeerId("");
    setLinkPropsValues({});
    setLinkPropsError(null);
    const opt = applicableLinkTypes.find((o) => o.lt.code === code && o.role === role);
    if (!opt) return;
    const peerOt = otMap.get(opt.peerTypeId);
    if (!peerOt) return;
    try {
      const res = await ontologyApi.listObjects({
        object_type_code: peerOt.code,
        page: 1,
        page_size: 100,
      });
      setCandidatePeers(res.items.filter((i) => i.id !== object?.id));
    } catch {
      setCandidatePeers([]);
    }
  };

  const handleCreateLink = async () => {
    if (!object || !selectedLinkTypeCode || !selectedPeerId) {
      toast.error("请选择关系类型与对端对象");
      return;
    }
    if (selectedLinkTypeObj?.properties_schema?.length && linkPropsError) {
      toast.error("关系边属性校验失败", linkPropsError);
      return;
    }
    setCreatingLink(true);
    try {
      await ontologyApi.createLink({
        link_type_code: selectedLinkTypeCode,
        source_object_id: linkRole === "source" ? object.id : selectedPeerId,
        target_object_id: linkRole === "source" ? selectedPeerId : object.id,
        properties: selectedLinkTypeObj?.properties_schema?.length ? linkPropsValues : {},
      });
      toast.success("关系连线已建立");
      setAddingLink(false);
      setSelectedPeerId("");
      setLinkPropsValues({});
      await loadLinks();
    } catch (err) {
      toast.error("建立关系失败", err instanceof ApiError ? err.message : String(err));
    } finally {
      setCreatingLink(false);
    }
  };

  const handleDeleteLink = async (linkId: string) => {
    const ok = await confirm({
      title: "解除关系连线",
      description: "确认解除当前实体与对端对象之间的这条关系连线吗？操作将写入审计日志。",
      confirmText: "确认解除",
      variant: "destructive",
    });
    if (!ok) return;
    try {
      await ontologyApi.deleteLink(linkId);
      toast.success("已解除关系连线");
      await loadLinks();
    } catch (err) {
      toast.error("解除失败", err instanceof ApiError ? err.message : String(err));
    }
  };

  const handleRecenter = async (newObjId: string) => {
    try {
      const target = await ontologyApi.getObject(newObjId);
      onSelectObject(target);
    } catch (err) {
      toast.error("切换节点失败", err instanceof ApiError ? err.message : String(err));
    }
  };

  return (
    <Dialog open={Boolean(object)} onOpenChange={(o) => !o && onClose()}>
      <DialogContent size="sheet-wide">
        {object && (
          <>
            <DialogHeader>
              <div className="flex items-start justify-between gap-3">
                <div className="flex items-start gap-3 min-w-0">
                  {headerImageUrl && (
                    <a
                      href={headerImageUrl}
                      target="_blank"
                      rel="noreferrer"
                      title="点击查看原图"
                      className="h-14 w-14 shrink-0 rounded-lg border border-border overflow-hidden flex items-center justify-center p-1 hover:ring-2 hover:ring-primary/50 transition-all"
                      style={CHECKERBOARD_BG_STYLE}
                    >
                      <img
                        src={headerImageUrl}
                        alt={object.title}
                        className="max-h-full max-w-full object-contain"
                      />
                    </a>
                  )}
                  <div className="min-w-0">
                    <div className="flex items-center gap-2 flex-wrap">
                      <Badge variant="default">{currentType?.name || "对象"}</Badge>
                      {object.state && (
                        <Badge variant="info" className="font-mono">
                          {object.state}
                        </Badge>
                      )}
                      <Badge
                        variant={
                          object.embedding_status === "ready"
                            ? "success"
                            : object.embedding_status === "failed"
                              ? "destructive"
                              : "secondary"
                        }
                      >
                        向量: {object.embedding_status}
                      </Badge>
                      <span className="font-mono text-[11px] text-muted-foreground">
                        v{object.version}
                      </span>
                    </div>
                    <DialogTitle className="mt-1.5">{object.title}</DialogTitle>
                    <DialogDescription className="font-mono text-[11px] mt-0.5">
                      ID: {object.id}
                      {object.external_id ? ` · external_id: ${object.external_id}` : ""}
                    </DialogDescription>
                  </div>
                </div>

                <div className="flex items-center gap-1.5 shrink-0 flex-wrap justify-end">
                  {quickNextStates
                    .filter((st) => st === "approved" || st === "published")
                    .map((st) => (
                      <Button
                        key={st}
                        size="xs"
                        disabled={transitioningState !== null}
                        onClick={() => handleQuickStateChange(st)}
                      >
                        {transitioningState === st ? (
                          <Loader2 className="h-3 w-3 animate-spin" />
                        ) : (
                          <CheckCircle2 className="h-3 w-3" />
                        )}
                        转为 {st}
                      </Button>
                    ))}
                  <Button
                    size="xs"
                    variant="outline"
                    onClick={() => onEdit(object)}
                  >
                    <Edit3 className="h-3 w-3" />
                    编辑
                  </Button>
                  {isAdmin && (
                    <Button
                      size="xs"
                      variant="outline"
                      className="text-destructive hover:bg-destructive/10"
                      onClick={() => onDelete(object)}
                    >
                      <Trash2 className="h-3 w-3" />
                      删除
                    </Button>
                  )}
                </div>
              </div>
            </DialogHeader>

            <Tabs
              value={tab}
              onValueChange={setTab}
              className="flex flex-1 flex-col overflow-hidden"
            >
              <div className="border-b border-border px-5 py-2 bg-muted/20 shrink-0">
                <TabsList>
                  <TabsTrigger value="props">属性详情</TabsTrigger>
                  <TabsTrigger value="graph">
                    <Network className="h-3.5 w-3.5" />
                    1~3 跳关系图谱
                  </TabsTrigger>
                  <TabsTrigger value="links">
                    <Link2 className="h-3.5 w-3.5" />
                    关联关系
                  </TabsTrigger>
                  <TabsTrigger value="docs">
                    <BookOpen className="h-3.5 w-3.5" />
                    挂载文档
                  </TabsTrigger>
                  <TabsTrigger value="events">
                    <Clock className="h-3.5 w-3.5" />
                    审计时间线
                  </TabsTrigger>
                </TabsList>
              </div>

              {/* 1. 属性详情 */}
              <TabsContent value="props" className="flex-1 overflow-y-auto p-5 space-y-4">
                <div className="rounded-xl border border-border divide-y divide-border/70">
                  {(currentType?.properties_schema || []).map((prop) => {
                    const val = object.properties?.[prop.name];
                    const isImg = isImageUrlValue(val);
                    const isJsonVal =
                      val !== null &&
                      val !== undefined &&
                      typeof val === "object" &&
                      !Array.isArray(val);
                    return (
                      <div
                        key={prop.name}
                        className="grid grid-cols-12 gap-3 px-4 py-2.5 text-xs"
                      >
                        <div className="col-span-4 text-muted-foreground">
                          <div className="font-medium text-foreground/90">{prop.label}</div>
                          <div className="font-mono text-[10px]">{prop.name}</div>
                        </div>
                        <div className="col-span-8 text-foreground break-words self-center">
                          {isImg ? (
                            <div className="flex items-start gap-3">
                              <a
                                href={val}
                                target="_blank"
                                rel="noreferrer"
                                className="h-28 w-28 shrink-0 rounded-lg border border-border overflow-hidden flex items-center justify-center p-1.5 hover:ring-2 hover:ring-primary/50 transition-all"
                                style={CHECKERBOARD_BG_STYLE}
                              >
                                <img
                                  src={val}
                                  alt={prop.label}
                                  className="max-h-full max-w-full object-contain"
                                />
                              </a>
                              <div className="min-w-0 flex-1 space-y-1">
                                <a
                                  href={val}
                                  target="_blank"
                                  rel="noreferrer"
                                  className="inline-flex items-center gap-1 text-[11px] text-primary hover:underline"
                                >
                                  <ExternalLink className="h-3 w-3" />
                                  打开原图
                                </a>
                                <div className="font-mono text-[10px] text-muted-foreground break-all">
                                  {val}
                                </div>
                              </div>
                            </div>
                          ) : isJsonVal || (Array.isArray(val) && val.some((x) => typeof x === "object" && x !== null)) ? (
                            <pre className="rounded-md bg-muted/50 p-2 font-mono text-[11px] overflow-x-auto max-h-56 whitespace-pre-wrap">
                              {JSON.stringify(val, null, 2)}
                            </pre>
                          ) : (
                            formatPropertyValue(val)
                          )}
                        </div>
                      </div>
                    );
                  })}
                  {(!currentType || currentType.properties_schema.length === 0) && (
                    <pre className="p-4 text-xs font-mono overflow-x-auto">
                      {JSON.stringify(object.properties, null, 2)}
                    </pre>
                  )}
                </div>

                <div className="grid grid-cols-2 gap-3 text-xs rounded-xl border border-border bg-muted/25 p-3.5">
                  <div>
                    <span className="text-muted-foreground">创建时间：</span>
                    <span className="font-mono">{formatDateTime(object.created_at)}</span>
                  </div>
                  <div>
                    <span className="text-muted-foreground">最后更新：</span>
                    <span className="font-mono">{formatDateTime(object.updated_at)}</span>
                  </div>
                </div>
              </TabsContent>

              {/* 2. 1~3 跳交互式图谱 */}
              <TabsContent
                value="graph"
                className="flex-1 flex flex-col overflow-hidden p-5 gap-3"
              >
                <div className="flex items-center justify-between gap-3 flex-wrap shrink-0">
                  <div className="flex items-center gap-2">
                    <span className="text-xs text-muted-foreground">展开跳数:</span>
                    {[1, 2, 3].map((d) => (
                      <Button
                        key={d}
                        size="xs"
                        variant={graphDepth === d ? "default" : "outline"}
                        onClick={() => setGraphDepth(d)}
                      >
                        {d} 跳
                      </Button>
                    ))}
                  </div>

                  <div className="flex items-center gap-2">
                    <span className="text-xs text-muted-foreground">方向:</span>
                    {(
                      [
                        ["both", "双向"],
                        ["out", "仅出边"],
                        ["in", "仅入边"],
                      ] as const
                    ).map(([dir, label]) => (
                      <Button
                        key={dir}
                        size="xs"
                        variant={graphDirection === dir ? "default" : "outline"}
                        onClick={() => setGraphDirection(dir)}
                      >
                        {label}
                      </Button>
                    ))}
                  </div>

                  {graph && (
                    <span className="font-mono text-[11px] text-muted-foreground">
                      {graph.nodes.length} 节点 · {graph.edges.length} 边
                    </span>
                  )}
                </div>

                <div className="flex-1 min-h-0">
                  {graphLoading ? (
                    <div className="flex h-full items-center justify-center gap-2 text-xs text-muted-foreground">
                      <Loader2 className="h-4 w-4 animate-spin" />
                      正在查询图谱子图...
                    </div>
                  ) : graph ? (
                    <InstanceSubgraph
                      rootId={graph.root_id}
                      nodesData={graph.nodes}
                      edgesData={graph.edges}
                      objectTypes={objectTypes}
                      linkTypes={linkTypes}
                      onRecenter={handleRecenter}
                      onInspectObject={(obj) => {
                        onSelectObject(obj);
                        setTab("props");
                      }}
                    />
                  ) : null}
                </div>
              </TabsContent>

              {/* 3. 关联关系管理 */}
              <TabsContent value="links" className="flex-1 overflow-y-auto p-5 space-y-4">
                <div className="flex items-center justify-between">
                  <div className="text-xs text-muted-foreground">
                    共 {links.length} 条直接关联关系（受 LinkType 基数约束保护）
                  </div>
                  <Button
                    size="xs"
                    onClick={() => {
                      setAddingLink((v) => !v);
                      if (!addingLink && applicableLinkTypes.length > 0) {
                        const first = applicableLinkTypes[0];
                        handleSelectLinkOption(`${first.lt.code}::${first.role}`);
                      }
                    }}
                    disabled={applicableLinkTypes.length === 0}
                  >
                    <Plus className="h-3 w-3" />
                    建立关联
                  </Button>
                </div>

                {addingLink && (
                  <div className="rounded-xl border border-primary/30 bg-primary/5 p-3.5 space-y-3">
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                      <div className="space-y-1">
                        <Label>关系类型与方向</Label>
                        <SelectField
                          value={`${selectedLinkTypeCode}::${linkRole}`}
                          onValueChange={handleSelectLinkOption}
                          placeholder="选择关系类型"
                          options={applicableLinkTypes.map((opt) => ({
                            value: `${opt.lt.code}::${opt.role}`,
                            label:
                              opt.role === "source"
                                ? `当前对象 —[${opt.lt.name}]→ ${otMap.get(opt.peerTypeId)?.name}`
                                : `${otMap.get(opt.peerTypeId)?.name} —[${opt.lt.name}]→ 当前对象`,
                          }))}
                        />
                      </div>
                      <div className="space-y-1">
                        <Label>选择对端对象实例</Label>
                        <Combobox
                          value={selectedPeerId}
                          onValueChange={setSelectedPeerId}
                          placeholder="搜索并选择对端对象..."
                          searchPlaceholder="输入标题或外部编码筛选..."
                          options={candidatePeers.map((p) => ({
                            value: p.id,
                            label: p.title,
                            subtitle: p.external_id || p.id.slice(0, 12),
                            badge: p.state || undefined,
                          }))}
                        />
                      </div>
                    </div>
                    {selectedLinkTypeObj?.properties_schema &&
                      selectedLinkTypeObj.properties_schema.length > 0 && (
                        <div className="rounded-lg border border-border bg-card p-3 space-y-2">
                          <div className="text-[11px] font-medium text-muted-foreground">
                            关系边属性（{selectedLinkTypeObj.name}）
                          </div>
                          <DynamicPropertyForm
                            schema={selectedLinkTypeObj.properties_schema}
                            onChange={handleLinkPropsChange}
                          />
                        </div>
                      )}
                    <div className="flex justify-end gap-2">
                      <Button
                        size="xs"
                        variant="outline"
                        onClick={() => setAddingLink(false)}
                      >
                        取消
                      </Button>
                      <Button
                        size="xs"
                        onClick={handleCreateLink}
                        disabled={creatingLink || !selectedPeerId}
                      >
                        {creatingLink ? "提交中..." : "确认建边"}
                      </Button>
                    </div>
                  </div>
                )}

                {linksLoading ? (
                  <div className="py-10 text-center text-xs text-muted-foreground">
                    加载关系中...
                  </div>
                ) : links.length === 0 ? (
                  <div className="rounded-xl border border-dashed border-border py-10 text-center text-xs text-muted-foreground">
                    暂无直接关联关系
                  </div>
                ) : (
                  <div className="space-y-2">
                    {links.map((lk) => {
                      const lt = ltMap.get(lk.link_type_id);
                      const isOut = lk.source_object_id === object.id;
                      const peerId = isOut ? lk.target_object_id : lk.source_object_id;
                      const peer = peerMap.get(peerId);
                      const peerType = peer ? otMap.get(peer.object_type_id) : undefined;
                      const edgePropEntries = Object.entries(lk.properties || {}).filter(
                        ([, v]) =>
                          v !== null &&
                          v !== undefined &&
                          v !== "" &&
                          (!Array.isArray(v) || v.length > 0)
                      );
                      const edgeLabelMap = new Map(
                        (lt?.properties_schema || []).map((p) => [p.name, p.label])
                      );
                      const peerThumb = extractPrimaryImageUrl(peer?.properties);
                      return (
                        <div
                          key={lk.id}
                          className="flex items-center justify-between gap-3 rounded-lg border border-border bg-card px-3.5 py-2.5 text-xs"
                        >
                          <div className="flex items-center gap-3 min-w-0 flex-1">
                            {peerThumb && (
                              <a
                                href={peerThumb}
                                target="_blank"
                                rel="noreferrer"
                                className="h-10 w-10 shrink-0 rounded-md border border-border overflow-hidden flex items-center justify-center p-0.5 hover:ring-2 hover:ring-primary/50"
                                style={CHECKERBOARD_BG_STYLE}
                              >
                                <img
                                  src={peerThumb}
                                  alt={peer?.title || peerId}
                                  loading="lazy"
                                  className="max-h-full max-w-full object-contain"
                                />
                              </a>
                            )}
                            <div className="min-w-0 space-y-1">
                              <div className="flex items-center gap-2 min-w-0 flex-wrap">
                                <ArrowLeftRight className="h-3.5 w-3.5 text-muted-foreground shrink-0" />
                                <Badge variant={isOut ? "default" : "secondary"}>
                                  {isOut
                                    ? lt?.name || "指向"
                                    : lt?.reverse_name || `被${lt?.name || "关联"}`}
                                </Badge>
                                {peerType && (
                                  <Badge variant="outline" className="text-[10px]">
                                    {peerType.name}
                                  </Badge>
                                )}
                                {peer?.state && (
                                  <Badge variant="secondary" className="font-mono text-[10px]">
                                    {peer.state}
                                  </Badge>
                                )}
                                <button
                                  className="font-medium text-foreground hover:text-primary hover:underline truncate text-left"
                                  onClick={() => peer && onSelectObject(peer)}
                                >
                                  {peer?.title || peerId}
                                </button>
                              </div>
                              {edgePropEntries.length > 0 && (
                                <div className="flex flex-wrap items-center gap-1.5 pl-5">
                                  {edgePropEntries.map(([pk, pv]) => (
                                    <Badge
                                      key={pk}
                                      variant="info"
                                      className="text-[10px] font-normal"
                                    >
                                      {edgeLabelMap.get(pk) || pk}: {formatPropertyValue(pv)}
                                    </Badge>
                                  ))}
                                </div>
                              )}
                            </div>
                          </div>
                          <Button
                            variant="ghost"
                            size="icon"
                            className="h-7 w-7 text-muted-foreground hover:text-destructive shrink-0"
                            onClick={() => handleDeleteLink(lk.id)}
                            title="解除关系"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </Button>
                        </div>
                      );
                    })}
                  </div>
                )}
              </TabsContent>

              {/* 4. 挂载文档 (RAG 知识库联动) */}
              <TabsContent value="docs" className="flex-1 overflow-y-auto p-5 space-y-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="text-xs text-muted-foreground">
                    挂载到此对象的 PRD、设计方案或测试报告将自动纳入 AI 与流程编排的图谱范围检索。
                  </div>
                  <div className="flex items-center gap-1.5 shrink-0">
                    <Button
                      size="xs"
                      variant="outline"
                      onClick={() => setCreateMdOpen(true)}
                    >
                      <FileCode2 className="h-3 w-3" />
                      写 Markdown
                    </Button>
                    <Button size="xs" onClick={() => setUploadDocOpen(true)}>
                      <Upload className="h-3 w-3" />
                      上传并挂载
                    </Button>
                  </div>
                </div>

                {/* 关联知识库已有文档 */}
                <div className="grid grid-cols-12 gap-2 rounded-xl border border-border bg-muted/15 p-3">
                  <div className="col-span-7">
                    <Combobox
                      value={bindDocId}
                      onValueChange={setBindDocId}
                      options={allDocOptions}
                      placeholder="从知识库关联已有文档..."
                      searchPlaceholder="搜索文档标题或标签..."
                    />
                  </div>
                  <div className="col-span-3">
                    <SelectField
                      value={bindDocRelation}
                      onValueChange={(v) => setBindDocRelation(v as DocLinkRelation)}
                      options={(Object.keys(DOC_RELATION_LABELS) as DocLinkRelation[]).map(
                        (k) => ({ value: k, label: DOC_RELATION_LABELS[k] })
                      )}
                    />
                  </div>
                  <div className="col-span-2">
                    <Button
                      size="sm"
                      className="w-full h-9"
                      onClick={handleBindExistingDoc}
                      disabled={!bindDocId || bindingDoc}
                    >
                      <Plus className="h-3.5 w-3.5" />
                      关联
                    </Button>
                  </div>
                </div>

                {docsLoading ? (
                  <div className="py-10 text-center text-xs text-muted-foreground">
                    <Loader2 className="h-4 w-4 animate-spin inline mr-1.5 text-primary" />
                    加载挂载文档...
                  </div>
                ) : mountedDocs.length === 0 ? (
                  <div className="rounded-xl border border-dashed border-border py-10 text-center text-xs text-muted-foreground">
                    当前对象尚未挂载任何知识文档，可点击上方按钮上传或从知识库关联。
                  </div>
                ) : (
                  <div className="space-y-2">
                    {mountedDocs.map((d) => {
                      const relObj = d.links.find((l) => l.object_id === object.id);
                      return (
                        <div
                          key={d.id}
                          className="flex items-center justify-between gap-3 rounded-xl border border-border bg-card px-3.5 py-2.5 text-xs"
                        >
                          <div className="min-w-0 space-y-1">
                            <div className="flex items-center gap-1.5 flex-wrap">
                              <Badge variant="default" className="text-[10px]">
                                {DOC_TYPE_LABELS[d.doc_type] || d.doc_type}
                              </Badge>
                              <Badge
                                variant={
                                  d.status === "ready"
                                    ? "success"
                                    : d.status === "failed"
                                      ? "destructive"
                                      : "warning"
                                }
                                className="text-[10px]"
                              >
                                {DOC_STATUS_LABELS[d.status] || d.status}
                              </Badge>
                              {relObj && (
                                <Badge variant="secondary" className="text-[10px]">
                                  {DOC_RELATION_LABELS[relObj.relation as DocLinkRelation] ||
                                    relObj.relation}
                                </Badge>
                              )}
                              <button
                                type="button"
                                onClick={() => setPreviewDocId(d.id)}
                                className="font-semibold text-foreground hover:text-primary hover:underline truncate text-left"
                              >
                                {d.title}
                              </button>
                            </div>
                            <div className="text-[11px] text-muted-foreground font-mono">
                              {d.chunk_count} 分块 · .{d.file_ext} · 更新于{" "}
                              {formatDateTime(d.updated_at)}
                            </div>
                          </div>

                          <div className="flex items-center gap-1 shrink-0">
                            <Button
                              size="xs"
                              variant="outline"
                              onClick={() => setPreviewDocId(d.id)}
                            >
                              <Eye className="h-3 w-3" />
                              阅读分块
                            </Button>
                            <Button
                              size="icon"
                              variant="ghost"
                              className="h-7 w-7 text-muted-foreground hover:text-destructive"
                              onClick={() => handleUnbindDoc(d.id)}
                              title="解绑此文档"
                            >
                              <Unlink className="h-3.5 w-3.5" />
                            </Button>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}
              </TabsContent>

              {/* 5. 审计事件时间线 */}
              <TabsContent value="events" className="flex-1 overflow-y-auto p-5">
                {eventsLoading ? (
                  <div className="py-10 text-center text-xs text-muted-foreground">
                    加载审计时间线...
                  </div>
                ) : events.length === 0 ? (
                  <div className="rounded-xl border border-dashed border-border py-10 text-center text-xs text-muted-foreground">
                    暂无变更审计记录
                  </div>
                ) : (
                  <div className="relative pl-5 space-y-4 before:absolute before:left-2 before:top-2 before:bottom-2 before:w-px before:bg-border">
                    {events.map((ev) => (
                      <div key={ev.id} className="relative">
                        <span className="absolute -left-[17px] top-1.5 h-2.5 w-2.5 rounded-full border-2 border-card bg-primary" />
                        <div className="rounded-lg border border-border bg-card p-3 space-y-2">
                          <div className="flex items-center justify-between gap-2 flex-wrap">
                            <div className="flex items-center gap-1.5">
                              <Badge variant="outline" className="font-mono">
                                {ev.event_type}
                              </Badge>
                              <Badge variant="secondary" className="text-[10px]">
                                {ev.actor_type}
                                {ev.actor_id ? `:${ev.actor_id.slice(0, 14)}` : ""}
                              </Badge>
                            </div>
                            <span className="font-mono text-[10px] text-muted-foreground">
                              {formatDateTime(ev.created_at)}
                            </span>
                          </div>
                          {ev.diff && Object.keys(ev.diff).length > 0 && (
                            <pre className="rounded bg-muted/60 p-2 font-mono text-[11px] overflow-x-auto max-h-40">
                              {JSON.stringify(ev.diff, null, 2)}
                            </pre>
                          )}
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </TabsContent>
            </Tabs>
          </>
        )}
      </DialogContent>

      {object && (
        <>
          <UploadDocumentModal
            open={uploadDocOpen}
            onOpenChange={setUploadDocOpen}
            defaultObjectId={object.id}
            defaultObjectLabel={`${currentType?.name || "对象"}：${object.title}`}
            onSuccess={() => loadMountedDocs()}
          />
          <MarkdownEditorModal
            open={createMdOpen}
            onOpenChange={setCreateMdOpen}
            defaultObjectId={object.id}
            defaultObjectLabel={`${currentType?.name || "对象"}：${object.title}`}
            onSuccess={() => loadMountedDocs()}
          />
          <DocumentDetailDrawer
            docId={previewDocId}
            onClose={() => setPreviewDocId(null)}
            onUpdated={() => loadMountedDocs()}
          />
        </>
      )}
    </Dialog>
  );
}
