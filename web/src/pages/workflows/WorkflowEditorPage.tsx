import {
  Background,
  BackgroundVariant,
  type Connection,
  Controls,
  type Edge,
  MarkerType,
  MiniMap,
  type Node,
  ReactFlow,
  ReactFlowProvider,
  applyEdgeChanges,
  applyNodeChanges,
  useReactFlow,
  type EdgeChange,
  type NodeChange,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import {
  ArrowLeft,
  BellRing,
  CheckCircle2,
  ExternalLink,
  History,
  Loader2,
  Play,
  Rocket,
  Save,
  Trash2,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { ApiError } from "@/api/client";
import { ontologyApi } from "@/api/ontology";
import { workflowApi } from "@/api/workflow";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Label, Textarea } from "@/components/ui/input";
import { cn } from "@/lib/utils";
import { useAuthStore } from "@/stores/authStore";
import { confirm } from "@/stores/confirmStore";
import { useThemeStore } from "@/stores/themeStore";
import { toast } from "@/stores/toastStore";
import type { ActionTypeOut, ObjectTypeOut } from "@/types/ontology";
import type {
  GraphEdge,
  GraphNode,
  NodeType,
  WorkflowGraph,
  WorkflowOut,
} from "@/types/workflow";
import { NodeInspector } from "./NodeInspector";
import {
  type NodeRuntimeStatus,
  type WorkflowCanvasNodeData,
  WorkflowNodeCard,
} from "./WorkflowNodeCard";
import { WorkflowRunDrawer } from "./WorkflowRunDrawer";
import { WorkflowTriggersModal } from "./WorkflowTriggersModal";
import { WorkflowVersionsModal } from "./WorkflowVersionsModal";
import { NODE_PALETTE_ORDER, NODE_TYPE_META } from "./workflowTemplates";

const nodeTypes = { workflowNode: WorkflowNodeCard };

const INSPECTOR_WIDTH_KEY = "ontology_workflow_inspector_width";
const DEFAULT_INSPECTOR_WIDTH = 380;
const MIN_INSPECTOR_WIDTH = 300;
const MAX_INSPECTOR_WIDTH = 760;

function readSavedInspectorWidth(): number {
  try {
    const raw = Number(localStorage.getItem(INSPECTOR_WIDTH_KEY));
    if (Number.isFinite(raw) && raw >= MIN_INSPECTOR_WIDTH && raw <= MAX_INSPECTOR_WIDTH) {
      return raw;
    }
  } catch {
    // ignore storage errors
  }
  return DEFAULT_INSPECTOR_WIDTH;
}

function graphToReactFlow(
  graph: WorkflowGraph,
  theme: "light" | "dark",
  runtimeStatuses: Record<string, NodeRuntimeStatus>
): { nodes: Node<WorkflowCanvasNodeData>[]; edges: Edge[] } {
  const nodes: Node<WorkflowCanvasNodeData>[] = (graph.nodes || []).map((gn, idx) => ({
    id: gn.id,
    type: "workflowNode",
    position: gn.position || { x: 80 + idx * 280, y: 180 },
    data: {
      graphNode: gn,
      runtimeStatus: runtimeStatuses[gn.id] || "idle",
    },
  }));

  const edges: Edge[] = (graph.edges || []).map((ge, idx) => ({
    id: `e-${ge.source}-${ge.target}-${ge.condition_key || idx}`,
    source: ge.source,
    target: ge.target,
    type: "smoothstep",
    animated: Boolean(ge.condition_key),
    label: ge.condition_key || undefined,
    data: { condition_key: ge.condition_key || null },
    labelStyle: {
      fontSize: 11,
      fontWeight: 600,
      fill: theme === "dark" ? "#f8fafc" : "#0f172a",
    },
    labelBgStyle: {
      fill: theme === "dark" ? "#1e293b" : "#ffffff",
      fillOpacity: 0.94,
    },
    labelBgPadding: [6, 3] as [number, number],
    labelBgBorderRadius: 6,
    style: {
      stroke: ge.condition_key
        ? ge.condition_key === "rejected"
          ? "#f43f5e"
          : "#10b981"
        : theme === "dark"
          ? "#60a5fa"
          : "#3b82f6",
      strokeWidth: 1.8,
    },
    markerEnd: {
      type: MarkerType.ArrowClosed,
      color: ge.condition_key
        ? ge.condition_key === "rejected"
          ? "#f43f5e"
          : "#10b981"
        : theme === "dark"
          ? "#60a5fa"
          : "#3b82f6",
    },
  }));

  return { nodes, edges };
}

function reactFlowToGraph(
  rfNodes: Node<WorkflowCanvasNodeData>[],
  rfEdges: Edge[]
): WorkflowGraph {
  const nodes: GraphNode[] = rfNodes.map((n) => ({
    ...n.data.graphNode,
    position: { x: Math.round(n.position.x), y: Math.round(n.position.y) },
  }));
  const edges: GraphEdge[] = rfEdges.map((e) => ({
    source: e.source,
    target: e.target,
    condition_key:
      ((e.data as { condition_key?: string | null } | undefined)?.condition_key ??
        (typeof e.label === "string" && e.label.trim() ? e.label.trim() : null)) ||
      null,
  }));
  return { nodes, edges };
}

function WorkflowEditorInner() {
  const { workflowId } = useParams<{ workflowId: string }>();
  const navigate = useNavigate();
  const { user } = useAuthStore();
  const isAdmin = user?.role === "admin";
  const { theme } = useThemeStore();
  const { screenToFlowPosition, fitView } = useReactFlow();

  const [workflow, setWorkflow] = useState<WorkflowOut | null>(null);
  const [objectTypes, setObjectTypes] = useState<ObjectTypeOut[]>([]);
  const [actionTypes, setActionTypes] = useState<ActionTypeOut[]>([]);
  const [loading, setLoading] = useState(true);

  const [rfNodes, setRfNodes] = useState<Node<WorkflowCanvasNodeData>[]>([]);
  const [rfEdges, setRfEdges] = useState<Edge[]>([]);
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [selectedEdgeId, setSelectedEdgeId] = useState<string | null>(null);
  const [isDirty, setIsDirty] = useState(false);
  const [saving, setSaving] = useState(false);

  const [publishOpen, setPublishOpen] = useState(false);
  const [changelog, setChangelog] = useState("");
  const [publishing, setPublishing] = useState(false);

  const [versionsOpen, setVersionsOpen] = useState(false);
  const [triggersOpen, setTriggersOpen] = useState(false);
  const [runOpen, setRunOpen] = useState(false);

  const [inspectorWidth, setInspectorWidth] = useState<number>(readSavedInspectorWidth);
  const [resizingInspector, setResizingInspector] = useState(false);
  const latestInspectorWidthRef = useRef(inspectorWidth);
  latestInspectorWidthRef.current = inspectorWidth;

  const canvasWrapperRef = useRef<HTMLDivElement | null>(null);

  const handleStartResizeInspector = useCallback(
    (e: React.MouseEvent<HTMLDivElement>) => {
      e.preventDefault();
      const startX = e.clientX;
      const startWidth = latestInspectorWidthRef.current;
      setResizingInspector(true);
      document.body.style.cursor = "col-resize";
      document.body.style.userSelect = "none";

      const handleMouseMove = (moveEvent: MouseEvent) => {
        const maxAllowed = Math.min(
          MAX_INSPECTOR_WIDTH,
          Math.max(MIN_INSPECTOR_WIDTH, Math.floor(window.innerWidth * 0.6))
        );
        const delta = startX - moveEvent.clientX;
        const nextWidth = Math.min(
          maxAllowed,
          Math.max(MIN_INSPECTOR_WIDTH, startWidth + delta)
        );
        setInspectorWidth(nextWidth);
      };

      const handleMouseUp = () => {
        setResizingInspector(false);
        document.body.style.cursor = "";
        document.body.style.userSelect = "";
        try {
          localStorage.setItem(
            INSPECTOR_WIDTH_KEY,
            String(Math.round(latestInspectorWidthRef.current))
          );
        } catch {
          // ignore storage errors
        }
        window.removeEventListener("mousemove", handleMouseMove);
        window.removeEventListener("mouseup", handleMouseUp);
      };

      window.addEventListener("mousemove", handleMouseMove);
      window.addEventListener("mouseup", handleMouseUp);
    },
    []
  );

  const handleResetInspectorWidth = useCallback(() => {
    setInspectorWidth(DEFAULT_INSPECTOR_WIDTH);
    try {
      localStorage.setItem(INSPECTOR_WIDTH_KEY, String(DEFAULT_INSPECTOR_WIDTH));
    } catch {
      // ignore storage errors
    }
  }, []);

  const loadWorkflow = useCallback(async () => {
    if (!workflowId) return;
    setLoading(true);
    try {
      const [wf, ots, acts] = await Promise.all([
        workflowApi.getWorkflow(workflowId),
        ontologyApi.listObjectTypes("active"),
        ontologyApi.listActionTypes("active"),
      ]);
      setWorkflow(wf);
      setObjectTypes(ots);
      setActionTypes(acts);
      const { nodes, edges } = graphToReactFlow(
        wf.draft_graph || { nodes: [], edges: [] },
        theme,
        {}
      );
      setRfNodes(nodes);
      setRfEdges(edges);
      setSelectedNodeId(null);
      setSelectedEdgeId(null);
      setIsDirty(false);
      setTimeout(() => fitView({ padding: 0.22, duration: 200 }), 40);
    } catch (err) {
      toast.error("加载流程画布失败", err instanceof ApiError ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, [workflowId, theme, fitView]);

  useEffect(() => {
    loadWorkflow();
  }, [loadWorkflow]);

  const applyRuntimeStatuses = useCallback(
    (nextStatuses: Record<string, NodeRuntimeStatus>) => {
      setRfNodes((prev) =>
        prev.map((n) => ({
          ...n,
          data: {
            ...n.data,
            runtimeStatus: nextStatuses[n.id] || "idle",
          },
        }))
      );
    },
    []
  );

  const onNodesChange = useCallback(
    (changes: NodeChange<Node<WorkflowCanvasNodeData>>[]) => {
      setRfNodes((nds) => applyNodeChanges(changes, nds));
      if (changes.some((c) => c.type === "position" || c.type === "remove")) {
        setIsDirty(true);
      }
    },
    []
  );

  const onEdgesChange = useCallback((changes: EdgeChange[]) => {
    setRfEdges((eds) => applyEdgeChanges(changes, eds));
    if (changes.some((c) => c.type === "remove")) {
      setIsDirty(true);
    }
  }, []);

  const onConnect = useCallback(
    (conn: Connection) => {
      if (!isAdmin || !conn.source || !conn.target) return;
      if (conn.source === conn.target) {
        toast.error("不支持单节点自环连线");
        return;
      }
      const targetNode = rfNodes.find((n) => n.id === conn.target);
      if (targetNode?.data.graphNode.type === "start") {
        toast.error("不允许连线指回开始节点 (start)");
        return;
      }
      const exists = rfEdges.some(
        (e) => e.source === conn.source && e.target === conn.target
      );
      if (exists) {
        toast.info("这两个节点之间已存在连线");
        return;
      }
      const newEdge: Edge = {
        id: `e-${conn.source}-${conn.target}-${Date.now()}`,
        source: conn.source,
        target: conn.target,
        type: "smoothstep",
        data: { condition_key: null },
        style: {
          stroke: theme === "dark" ? "#60a5fa" : "#3b82f6",
          strokeWidth: 1.8,
        },
        markerEnd: {
          type: MarkerType.ArrowClosed,
          color: theme === "dark" ? "#60a5fa" : "#3b82f6",
        },
      };
      setRfEdges((prev) => [...prev, newEdge]);
      setSelectedEdgeId(newEdge.id);
      setSelectedNodeId(null);
      setIsDirty(true);
    },
    [isAdmin, rfNodes, rfEdges, theme]
  );

  const addNodeAt = useCallback(
    (type: NodeType, pos?: { x: number; y: number }) => {
      if (!isAdmin) return;
      if (type === "start" && rfNodes.some((n) => n.data.graphNode.type === "start")) {
        toast.error("每条流程仅允许有 1 个 start 开始节点");
        return;
      }
      const meta = NODE_TYPE_META[type];
      let idx = 1;
      let nid = type === "start" ? "start" : `${type}_${idx}`;
      const existingIds = new Set(rfNodes.map((n) => n.id));
      while (existingIds.has(nid)) {
        idx++;
        nid = `${type}_${idx}`;
      }

      const position = pos || {
        x: 160 + (rfNodes.length % 4) * 240,
        y: 120 + Math.floor(rfNodes.length / 4) * 150,
      };
      const gn: GraphNode = {
        id: nid,
        type,
        name: meta.label,
        config: meta.defaultConfig(),
        position,
      };
      const newRfNode: Node<WorkflowCanvasNodeData> = {
        id: nid,
        type: "workflowNode",
        position,
        data: { graphNode: gn, runtimeStatus: "idle" },
      };
      setRfNodes((prev) => [...prev, newRfNode]);
      setSelectedNodeId(nid);
      setSelectedEdgeId(null);
      setIsDirty(true);
    },
    [isAdmin, rfNodes]
  );

  const handleDrop = useCallback(
    (event: React.DragEvent) => {
      event.preventDefault();
      const type = event.dataTransfer.getData("application/ontology-node") as NodeType;
      if (!type || !NODE_TYPE_META[type]) return;
      const position = screenToFlowPosition({
        x: event.clientX,
        y: event.clientY,
      });
      addNodeAt(type, position);
    },
    [screenToFlowPosition, addNodeAt]
  );

  const handleUpdateNode = useCallback(
    (nodeId: string, updater: (n: GraphNode) => GraphNode) => {
      setRfNodes((prev) =>
        prev.map((n) =>
          n.id === nodeId
            ? { ...n, data: { ...n.data, graphNode: updater(n.data.graphNode) } }
            : n
        )
      );
      setIsDirty(true);
    },
    []
  );

  const handleDeleteNode = useCallback((nodeId: string) => {
    setRfNodes((prev) => prev.filter((n) => n.id !== nodeId));
    setRfEdges((prev) =>
      prev.filter((e) => e.source !== nodeId && e.target !== nodeId)
    );
    setSelectedNodeId(null);
    setIsDirty(true);
  }, []);

  const handleUpdateEdge = useCallback(
    (edgeId: string, conditionKey: string | null) => {
      setRfEdges((prev) =>
        prev.map((e) => {
          if (e.id !== edgeId) return e;
          const stroke = conditionKey
            ? conditionKey === "rejected"
              ? "#f43f5e"
              : "#10b981"
            : theme === "dark"
              ? "#60a5fa"
              : "#3b82f6";
          return {
            ...e,
            animated: Boolean(conditionKey),
            label: conditionKey || undefined,
            data: { condition_key: conditionKey },
            style: { stroke, strokeWidth: 1.8 },
            markerEnd: { type: MarkerType.ArrowClosed, color: stroke },
          };
        })
      );
      setIsDirty(true);
    },
    [theme]
  );

  const handleDeleteEdge = useCallback((edgeId: string) => {
    setRfEdges((prev) => prev.filter((e) => e.id !== edgeId));
    setSelectedEdgeId(null);
    setIsDirty(true);
  }, []);

  const handleSaveDraft = async (): Promise<boolean> => {
    if (!workflow) return false;
    setSaving(true);
    try {
      const draft_graph = reactFlowToGraph(rfNodes, rfEdges);
      const updated = await workflowApi.updateWorkflow(workflow.id, { draft_graph });
      setWorkflow(updated);
      setIsDirty(false);
      toast.success("草稿已保存", updated.name);
      return true;
    } catch (err) {
      toast.error("保存草稿失败", err instanceof ApiError ? err.message : String(err));
      return false;
    } finally {
      setSaving(false);
    }
  };

  const handlePublish = async (customChangelog?: string): Promise<boolean> => {
    if (!workflow) return false;
    setPublishing(true);
    try {
      if (isDirty) {
        const saved = await handleSaveDraft();
        if (!saved) return false;
      }
      const ver = await workflowApi.publishWorkflow(
        workflow.id,
        customChangelog ?? (changelog.trim() || "发布版本")
      );
      const refreshed = await workflowApi.getWorkflow(workflow.id);
      setWorkflow(refreshed);
      setPublishOpen(false);
      setChangelog("");
      toast.success(`发布成功 (v${ver.version_no})`, "拓扑校验通过，可立即运行");
      return true;
    } catch (err) {
      toast.error("发布校验未通过", err instanceof ApiError ? err.message : String(err));
      return false;
    } finally {
      setPublishing(false);
    }
  };

  const handleDeleteWorkflow = async () => {
    if (!workflow) return;
    const ok = await confirm({
      title: `删除编排流程「${workflow.name}」`,
      description: `确认删除流程 ${workflow.code} 吗？删除后不可恢复。`,
      confirmText: "确认删除",
      variant: "destructive",
    });
    if (!ok) return;
    try {
      await workflowApi.deleteWorkflow(workflow.id);
      toast.success("已删除流程", workflow.name);
      navigate("/workflows", { replace: true });
    } catch (err) {
      toast.error("删除失败", err instanceof ApiError ? err.message : String(err));
    }
  };

  const handleBackToList = async () => {
    if (isDirty) {
      const ok = await confirm({
        title: "存在未保存的画布修改",
        description: "离开编排器将丢弃当前未保存的草稿改动，确定返回流程列表吗？",
        confirmText: "放弃修改并返回",
        cancelText: "留在画布",
        variant: "destructive",
      });
      if (!ok) return;
    }
    navigate("/workflows");
  };

  const selectedNode = useMemo(
    () => rfNodes.find((n) => n.id === selectedNodeId)?.data.graphNode || null,
    [rfNodes, selectedNodeId]
  );
  const selectedEdge = useMemo(() => {
    const e = rfEdges.find((edge) => edge.id === selectedEdgeId);
    if (!e) return null;
    return {
      id: e.id,
      source: e.source,
      target: e.target,
      condition_key:
        ((e.data as { condition_key?: string | null } | undefined)?.condition_key ??
          (typeof e.label === "string" ? e.label : null)) ||
        null,
    };
  }, [rfEdges, selectedEdgeId]);

  const sourceNodeOfEdge = useMemo(() => {
    if (!selectedEdge) return null;
    return rfNodes.find((n) => n.id === selectedEdge.source)?.data.graphNode || null;
  }, [rfNodes, selectedEdge]);

  const currentGraph = useMemo(
    () => reactFlowToGraph(rfNodes, rfEdges),
    [rfNodes, rfEdges]
  );

  if (loading) {
    return (
      <div className="flex h-full items-center justify-center gap-2 text-xs text-muted-foreground">
        <Loader2 className="h-4 w-4 animate-spin text-primary" />
        加载流程编排画布...
      </div>
    );
  }

  if (!workflow) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-3 text-xs text-muted-foreground">
        <div>未找到对应流程</div>
        <Button size="sm" onClick={() => navigate("/workflows")}>
          返回流程列表
        </Button>
      </div>
    );
  }

  return (
    <div className="flex h-full flex-col overflow-hidden">
      {/* 顶部沉浸式编辑器工具条 */}
      <div className="flex items-center justify-between gap-3 border-b border-border bg-card/70 px-4 py-2.5 flex-wrap shrink-0">
        <div className="flex items-center gap-2 min-w-0">
          <Button
            size="xs"
            variant="ghost"
            onClick={handleBackToList}
            className="text-muted-foreground hover:text-foreground shrink-0"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            返回列表
          </Button>
          <div className="h-4 w-px bg-border shrink-0" />
          <div className="flex items-center gap-2 min-w-0 flex-wrap">
            <span className="text-sm font-semibold truncate">{workflow.name}</span>
            <Badge variant="outline" className="font-mono text-[10px]">
              {workflow.code}
            </Badge>
            <Badge
              variant={workflow.status === "published" ? "success" : "secondary"}
            >
              {workflow.status === "published" ? (
                <>
                  <CheckCircle2 className="h-2.5 w-2.5" />
                  已发布
                </>
              ) : (
                "草稿"
              )}
            </Badge>
            {isDirty && (
              <Badge variant="warning" className="text-[10px]">
                未保存修改
              </Badge>
            )}
          </div>
        </div>

        <div className="flex items-center gap-1.5 flex-wrap">
          {workflow.status === "published" && (
            <Button
              size="xs"
              variant="outline"
              onClick={() => navigate(`/workflows/${workflow.id}/run`)}
            >
              <ExternalLink className="h-3 w-3" />
              前往运行页
            </Button>
          )}
          <Button size="xs" variant="outline" onClick={() => setVersionsOpen(true)}>
            <History className="h-3 w-3" />
            历史版本
          </Button>
          <Button size="xs" variant="outline" onClick={() => setTriggersOpen(true)}>
            <BellRing className="h-3 w-3" />
            事件触发器
          </Button>
          {isAdmin && (
            <>
              <Button
                size="xs"
                variant="outline"
                onClick={handleSaveDraft}
                disabled={saving || !isDirty}
              >
                <Save className="h-3 w-3" />
                {saving ? "保存中..." : "保存草稿"}
              </Button>
              <Button
                size="xs"
                variant="outline"
                className="border-primary/40 text-primary hover:bg-primary/10"
                onClick={() => setPublishOpen(true)}
              >
                <Rocket className="h-3 w-3" />
                校验并发布
              </Button>
            </>
          )}
          <Button size="xs" onClick={() => setRunOpen(true)}>
            <Play className="h-3 w-3" />
            画布试运行
          </Button>
          {isAdmin && (
            <Button
              size="icon"
              variant="ghost"
              className="h-7 w-7 text-muted-foreground hover:text-destructive"
              onClick={handleDeleteWorkflow}
              title="删除流程"
            >
              <Trash2 className="h-3.5 w-3.5" />
            </Button>
          )}
        </div>
      </div>

      {/* 三栏画布区 */}
      <div className="flex flex-1 min-h-0 overflow-hidden">
        <aside className="w-52 shrink-0 border-r border-border bg-card/40 flex flex-col overflow-hidden">
          <div className="px-3.5 py-2.5 border-b border-border">
            <div className="text-xs font-semibold">
              节点物料库 ({NODE_PALETTE_ORDER.length} 类)
            </div>
            <div className="text-[10px] text-muted-foreground mt-0.5">
              {isAdmin ? "拖拽至画布或点击直接添加" : "当前为只读预览模式"}
            </div>
          </div>
          <div className="flex-1 overflow-y-auto p-2 space-y-1.5">
            {NODE_PALETTE_ORDER.map((type) => {
              const meta = NODE_TYPE_META[type];
              return (
                <div
                  key={type}
                  draggable={isAdmin}
                  onDragStart={(e) => {
                    e.dataTransfer.setData("application/ontology-node", type);
                    e.dataTransfer.effectAllowed = "move";
                  }}
                  onClick={() => isAdmin && addNodeAt(type)}
                  className={cn(
                    "rounded-lg border border-border bg-card p-2.5 transition-all select-none",
                    isAdmin
                      ? "cursor-grab active:cursor-grabbing hover:border-primary/50 hover:shadow-sm"
                      : "opacity-75 cursor-default"
                  )}
                >
                  <div className="flex items-center gap-1.5">
                    <span className={cn("h-2 w-2 rounded-full shrink-0", meta.dotClass)} />
                    <span className="text-xs font-medium truncate">{meta.label}</span>
                  </div>
                  <div className="text-[10px] text-muted-foreground mt-1 line-clamp-2 leading-snug">
                    {meta.shortDesc}
                  </div>
                </div>
              );
            })}
          </div>
        </aside>

        <div
          ref={canvasWrapperRef}
          className="flex-1 min-w-0 h-full bg-background relative"
          onDragOver={(e) => {
            e.preventDefault();
            e.dataTransfer.dropEffect = "move";
          }}
          onDrop={handleDrop}
        >
          <ReactFlow
            nodes={rfNodes}
            edges={rfEdges}
            nodeTypes={nodeTypes}
            colorMode={theme}
            nodesDraggable={isAdmin}
            nodesConnectable={isAdmin}
            elementsSelectable
            onNodesChange={onNodesChange}
            onEdgesChange={onEdgesChange}
            onConnect={onConnect}
            onNodeClick={(_, node) => {
              setSelectedNodeId(node.id);
              setSelectedEdgeId(null);
            }}
            onEdgeClick={(_, edge) => {
              setSelectedEdgeId(edge.id);
              setSelectedNodeId(null);
            }}
            onPaneClick={() => {
              setSelectedNodeId(null);
              setSelectedEdgeId(null);
            }}
            fitView
            fitViewOptions={{ padding: 0.22 }}
          >
            <Background
              variant={BackgroundVariant.Dots}
              gap={20}
              size={1}
              color={theme === "dark" ? "#334155" : "#cbd5e1"}
            />
            <Controls />
            <MiniMap pannable zoomable />
          </ReactFlow>

          <div className="pointer-events-none absolute bottom-3 left-14 z-10 rounded-lg border border-border/80 bg-card/85 backdrop-blur px-3 py-1.5 text-[11px] text-muted-foreground shadow-sm">
            {rfNodes.length} 个节点 · {rfEdges.length} 条连线 · 点击「开始节点」可定义业务入参表单字段
          </div>
        </div>

        {/* 可拖拽调整宽度的分割手柄 */}
        <div
          role="separator"
          aria-orientation="vertical"
          aria-label="调整右侧配置栏宽度"
          title="拖拽调整右侧配置栏宽度（双击重置默认宽度）"
          onMouseDown={handleStartResizeInspector}
          onDoubleClick={handleResetInspectorWidth}
          className={cn(
            "group relative w-1.5 -ml-0.5 shrink-0 cursor-col-resize select-none z-20 flex items-center justify-center transition-colors",
            resizingInspector ? "bg-primary/25" : "hover:bg-primary/15"
          )}
        >
          <div
            className={cn(
              "h-full w-px transition-colors",
              resizingInspector
                ? "bg-primary w-0.5"
                : "bg-border group-hover:bg-primary/70"
            )}
          />
          <div
            className={cn(
              "pointer-events-none absolute h-8 w-1 rounded-full transition-opacity",
              resizingInspector
                ? "bg-primary opacity-100"
                : "bg-muted-foreground/45 opacity-0 group-hover:opacity-100"
            )}
          />
        </div>

        <aside
          style={{ width: `${inspectorWidth}px` }}
          className="shrink-0 bg-card/60 overflow-hidden"
        >
          <NodeInspector
            selectedNode={selectedNode}
            selectedEdge={selectedEdge}
            sourceNodeOfEdge={sourceNodeOfEdge}
            objectTypes={objectTypes}
            actionTypes={actionTypes}
            isAdmin={isAdmin}
            onUpdateNode={handleUpdateNode}
            onDeleteNode={handleDeleteNode}
            onUpdateEdge={handleUpdateEdge}
            onDeleteEdge={handleDeleteEdge}
          />
        </aside>
      </div>

      {/* 发布版本弹窗 */}
      <Dialog open={publishOpen} onOpenChange={setPublishOpen}>
        <DialogContent size="md">
          <DialogHeader>
            <DialogTitle>校验并发布冻结版本</DialogTitle>
            <DialogDescription>
              后端将执行强拓扑校验，通过后生成不可变版本供业务运行页与事件触发器调用。
            </DialogDescription>
          </DialogHeader>
          <DialogBody className="space-y-2">
            <Label>本次发布变更说明 (changelog)</Label>
            <Textarea
              value={changelog}
              onChange={(e) => setChangelog(e.target.value)}
              placeholder="例如：补充 Start 节点入参定义与审批分流节点"
              className="min-h-[84px] text-xs"
            />
          </DialogBody>
          <DialogFooter>
            <Button variant="outline" size="sm" onClick={() => setPublishOpen(false)}>
              取消
            </Button>
            <Button size="sm" onClick={() => handlePublish()} disabled={publishing}>
              <Rocket className="h-3.5 w-3.5" />
              {publishing ? "校验发布中..." : "确认发布"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <WorkflowVersionsModal
        open={versionsOpen}
        onOpenChange={setVersionsOpen}
        workflow={workflow}
        isAdmin={isAdmin}
        onRestoreGraph={(graph, verNo) => {
          const { nodes, edges } = graphToReactFlow(graph, theme, {});
          setRfNodes(nodes);
          setRfEdges(edges);
          setIsDirty(true);
          toast.info(`已载入 v${verNo} 到当前草稿`, "点击「保存草稿」即可持久化");
        }}
      />

      <WorkflowTriggersModal
        open={triggersOpen}
        onOpenChange={setTriggersOpen}
        workflow={workflow}
        objectTypes={objectTypes}
        isAdmin={isAdmin}
      />

      <WorkflowRunDrawer
        open={runOpen}
        onOpenChange={setRunOpen}
        workflow={workflow}
        currentGraph={currentGraph}
        objectTypes={objectTypes}
        isDirty={isDirty}
        isAdmin={isAdmin}
        onSaveAndPublish={() => handlePublish("试运行前自动发布")}
        onNodeStatusChange={applyRuntimeStatuses}
      />
    </div>
  );
}

export function WorkflowEditorPage() {
  return (
    <ReactFlowProvider>
      <WorkflowEditorInner />
    </ReactFlowProvider>
  );
}
