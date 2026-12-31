import {
  Background,
  BackgroundVariant,
  BaseEdge,
  Controls,
  type Edge,
  EdgeLabelRenderer,
  type EdgeProps,
  Handle,
  MarkerType,
  type Node,
  type NodeProps,
  Position,
  ReactFlow,
  ReactFlowProvider,
  getBezierPath,
  useReactFlow,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import {
  Crosshair,
  ExternalLink,
  Eye,
  EyeOff,
  GitFork,
  Maximize2,
  Radar,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { cn, formatPropertyValue, getTypeColor } from "@/lib/utils";
import { useThemeStore } from "@/stores/themeStore";
import type { LinkOut, LinkTypeOut, ObjectOut, ObjectTypeOut } from "@/types/ontology";

type LayoutMode = "hierarchy" | "focus";

interface InstanceNodeData extends Record<string, unknown> {
  obj: ObjectOut;
  typeName: string;
  typeCode: string;
  isRoot: boolean;
  dimmed: boolean;
  highlighted: boolean;
}

interface RelationEdgeData extends Record<string, unknown> {
  label: string;
  linkTypeId: string;
  color: string;
  dimmed: boolean;
  highlighted: boolean;
  showLabel: boolean;
  labelRatio: number; // 0.3 ~ 0.7 错峰防标签重叠
}

/** 稳定且高区分度的关系边调色板 */
const LINK_COLORS = [
  "#3b82f6", // blue
  "#8b5cf6", // violet
  "#10b981", // emerald
  "#f59e0b", // amber
  "#ec4899", // pink
  "#06b6d4", // cyan
];

function getLinkColor(code: string): string {
  let hash = 0;
  for (let i = 0; i < code.length; i++) {
    hash = (hash * 31 + code.charCodeAt(i)) | 0;
  }
  return LINK_COLORS[Math.abs(hash) % LINK_COLORS.length];
}

/** 四个方向的双向隐形端口样式，彻底避免反向边绕回穿卡 */
const HIDDEN_HANDLE_STYLE = "!h-2 !w-2 !opacity-0 !pointer-events-none";

function InstanceNodeCard({ data }: NodeProps<Node<InstanceNodeData>>) {
  const { obj, typeName, typeCode, isRoot, dimmed, highlighted } = data;
  const color = getTypeColor(typeCode);
  const previewEntries = Object.entries(obj.properties || {})
    .filter(
      ([k]) =>
        k !== "title" &&
        k !== "name" &&
        k !== "full_name" &&
        k !== "status" &&
        k !== "description" &&
        k !== "highlights"
    )
    .slice(0, 2);

  return (
    <div
      className={cn(
        "w-[228px] rounded-xl border bg-card px-3 py-2.5 shadow-sm transition-all duration-150",
        isRoot
          ? "border-primary ring-2 ring-primary/35 shadow-md"
          : highlighted
            ? "border-primary/70 ring-1 ring-primary/25 shadow-md"
            : "border-border hover:border-primary/50 hover:shadow-md",
        dimmed && "opacity-25 saturate-50"
      )}
    >
      {/* 四方向双向端口，由布局器按几何位置自动路由 */}
      <Handle id="tgt-left" type="target" position={Position.Left} className={HIDDEN_HANDLE_STYLE} />
      <Handle id="src-left" type="source" position={Position.Left} className={HIDDEN_HANDLE_STYLE} />
      <Handle id="tgt-right" type="target" position={Position.Right} className={HIDDEN_HANDLE_STYLE} />
      <Handle id="src-right" type="source" position={Position.Right} className={HIDDEN_HANDLE_STYLE} />
      <Handle id="tgt-top" type="target" position={Position.Top} className={HIDDEN_HANDLE_STYLE} />
      <Handle id="src-top" type="source" position={Position.Top} className={HIDDEN_HANDLE_STYLE} />
      <Handle id="tgt-bottom" type="target" position={Position.Bottom} className={HIDDEN_HANDLE_STYLE} />
      <Handle id="src-bottom" type="source" position={Position.Bottom} className={HIDDEN_HANDLE_STYLE} />

      <div className="flex items-center justify-between gap-1.5 mb-1.5">
        <div className="flex items-center gap-1 min-w-0">
          <span
            className={cn(
              "inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] font-medium border shrink-0",
              color.bg,
              color.text,
              color.border
            )}
          >
            <span className={cn("h-1.5 w-1.5 rounded-full", color.dot)} />
            {typeName}
          </span>
          {isRoot && (
            <Badge variant="default" className="text-[9px] px-1 py-0">
              当前
            </Badge>
          )}
        </div>
        {obj.state && (
          <Badge variant="outline" className="text-[10px] px-1.5 py-0 font-mono shrink-0">
            {obj.state}
          </Badge>
        )}
      </div>

      <div className="text-xs font-semibold text-foreground line-clamp-2 leading-snug">
        {obj.title}
      </div>

      {previewEntries.length > 0 && (
        <div className="mt-2 pt-1.5 border-t border-border/60 space-y-0.5">
          {previewEntries.map(([k, v]) => (
            <div key={k} className="flex items-center justify-between gap-2 text-[10px]">
              <span className="text-muted-foreground font-mono truncate">{k}</span>
              <span className="text-foreground/90 truncate max-w-[125px]">
                {formatPropertyValue(v)}
              </span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

/** 贝塞尔平滑边 + 按比例错峰定位标签 + 悬停聚焦高亮 */
function RelationEdge({
  id,
  sourceX,
  sourceY,
  targetX,
  targetY,
  sourcePosition,
  targetPosition,
  markerEnd,
  data,
}: EdgeProps<Edge<RelationEdgeData>>) {
  const edgeData = data;
  const color = edgeData?.color || "#64748b";
  const dimmed = Boolean(edgeData?.dimmed);
  const highlighted = Boolean(edgeData?.highlighted);
  const showLabel = Boolean(edgeData?.showLabel || highlighted);
  const ratio = edgeData?.labelRatio ?? 0.5;

  const [edgePath] = getBezierPath({
    sourceX,
    sourceY,
    sourcePosition,
    targetX,
    targetY,
    targetPosition,
    curvature: 0.28,
  });

  // 沿三次贝塞尔曲线估算错峰标签坐标，避开中心交叉拥堵点
  const dx = Math.abs(targetX - sourceX);
  const offset = Math.max(40, dx * 0.28);
  const c1x =
    sourcePosition === Position.Right
      ? sourceX + offset
      : sourcePosition === Position.Left
        ? sourceX - offset
        : sourceX;
  const c1y =
    sourcePosition === Position.Bottom
      ? sourceY + offset
      : sourcePosition === Position.Top
        ? sourceY - offset
        : sourceY;
  const c2x =
    targetPosition === Position.Left
      ? targetX - offset
      : targetPosition === Position.Right
        ? targetX + offset
        : targetX;
  const c2y =
    targetPosition === Position.Top
      ? targetY - offset
      : targetPosition === Position.Bottom
        ? targetY + offset
        : targetY;

  const t = ratio;
  const mt = 1 - t;
  const labelX =
    mt * mt * mt * sourceX +
    3 * mt * mt * t * c1x +
    3 * mt * t * t * c2x +
    t * t * t * targetX;
  const labelY =
    mt * mt * mt * sourceY +
    3 * mt * mt * t * c1y +
    3 * mt * t * t * c2y +
    t * t * t * targetY;

  return (
    <>
      <BaseEdge
        id={id}
        path={edgePath}
        markerEnd={markerEnd}
        style={{
          stroke: color,
          strokeWidth: highlighted ? 2.4 : 1.6,
          opacity: dimmed ? 0.14 : highlighted ? 1 : 0.72,
          transition: "opacity 150ms ease, stroke-width 150ms ease",
        }}
      />
      {showLabel && !dimmed && edgeData?.label && (
        <EdgeLabelRenderer>
          <div
            style={{
              position: "absolute",
              transform: `translate(-50%, -50%) translate(${labelX}px, ${labelY}px)`,
              pointerEvents: "none",
              borderColor: highlighted ? color : undefined,
            }}
            className={cn(
              "rounded-md border px-1.5 py-0.5 text-[10px] font-medium shadow-sm whitespace-nowrap transition-all",
              highlighted
                ? "bg-card text-foreground shadow-md scale-105 z-20"
                : "bg-card/92 border-border text-muted-foreground"
            )}
          >
            <span
              className="inline-block h-1.5 w-1.5 rounded-full mr-1 align-middle"
              style={{ backgroundColor: color }}
            />
            {edgeData.label}
          </div>
        </EdgeLabelRenderer>
      )}
    </>
  );
}

const nodeTypes = { instanceNode: InstanceNodeCard };
const edgeTypes = { relationEdge: RelationEdge };

/**
 * 布局算法 A（默认·层次拓扑）：
 * 1. 基于真实有向边执行去环最长路径拓扑分层（如 片区 -> 小区 / 员工 -> 房产）
 * 2. 将无入度分支源点（如直接指向房产的经纪人）向右拉齐到 min(子节点层级)-1，消除跨列长边
 * 3. 同列内按对象类型聚类 + 邻接重心排序，最小化连线交叉
 */
function computeHierarchyLayout(
  nodesData: ObjectOut[],
  edgesData: LinkOut[],
  rootId?: string
): Map<string, { x: number; y: number }> {
  const pos = new Map<string, { x: number; y: number }>();
  if (nodesData.length === 0) return pos;

  const nodeIds = new Set(nodesData.map((n) => n.id));
  const outAdj = new Map<string, string[]>();
  const inAdj = new Map<string, string[]>();
  const inDeg = new Map<string, number>();

  nodesData.forEach((n) => {
    outAdj.set(n.id, []);
    inAdj.set(n.id, []);
    inDeg.set(n.id, 0);
  });

  // 去重统计有向边
  const edgePairSet = new Set<string>();
  edgesData.forEach((e) => {
    if (
      e.source_object_id === e.target_object_id ||
      !nodeIds.has(e.source_object_id) ||
      !nodeIds.has(e.target_object_id)
    ) {
      return;
    }
    const key = `${e.source_object_id}->${e.target_object_id}`;
    if (edgePairSet.has(key)) return;
    edgePairSet.add(key);
    outAdj.get(e.source_object_id)!.push(e.target_object_id);
    inAdj.get(e.target_object_id)!.push(e.source_object_id);
    inDeg.set(e.target_object_id, (inDeg.get(e.target_object_id) || 0) + 1);
  });

  // 1. 去环拓扑排序 + 最长路径定层
  const remIn = new Map(inDeg);
  const visited = new Set<string>();
  const topoOrder: string[] = [];

  while (topoOrder.length < nodesData.length) {
    const ready = nodesData
      .filter((n) => !visited.has(n.id) && (remIn.get(n.id) || 0) <= 0)
      .map((n) => n.id);

    if (ready.length === 0) {
      // 有环时择优破环：选剩余节点中入度最小者
      const fallback = nodesData
        .filter((n) => !visited.has(n.id))
        .sort((a, b) => (remIn.get(a.id) || 0) - (remIn.get(b.id) || 0))[0];
      if (!fallback) break;
      ready.push(fallback.id);
    }

    for (const u of ready) {
      if (visited.has(u)) continue;
      visited.add(u);
      topoOrder.push(u);
      for (const v of outAdj.get(u) || []) {
        if (!visited.has(v)) {
          remIn.set(v, (remIn.get(v) || 1) - 1);
        }
      }
    }
  }

  const orderIdx = new Map(topoOrder.map((id, i) => [id, i]));
  const rank = new Map<string, number>();
  topoOrder.forEach((id) => rank.set(id, 0));

  for (const u of topoOrder) {
    const ru = rank.get(u) || 0;
    for (const v of outAdj.get(u) || []) {
      if ((orderIdx.get(v) ?? 0) > (orderIdx.get(u) ?? 0)) {
        rank.set(v, Math.max(rank.get(v) || 0, ru + 1));
      }
    }
  }

  // 2. 关键优化：无入度节点（如直接指向房源的经纪人）右拉到 min(子节点层级)-1，彻底避免跨列飞线
  for (const u of topoOrder) {
    if ((inDeg.get(u) || 0) === 0) {
      const children = (outAdj.get(u) || []).filter(
        (v) => (orderIdx.get(v) ?? 0) > (orderIdx.get(u) ?? 0)
      );
      if (children.length > 0) {
        const minChildRank = Math.min(...children.map((v) => rank.get(v) ?? 1));
        if (minChildRank > 0) {
          rank.set(u, minChildRank - 1);
        }
      }
    }
  }

  // 3. 分列并在每列内按对象类型与重心排序
  const cols = new Map<number, ObjectOut[]>();
  nodesData.forEach((n) => {
    const r = rank.get(n.id) || 0;
    if (!cols.has(r)) cols.set(r, []);
    cols.get(r)!.push(n);
  });

  const sortedRanks = Array.from(cols.keys()).sort((a, b) => a - b);
  const yIndexMap = new Map<string, number>();
  const COL_X_STEP = 390;
  const ROW_Y_STEP = 152;

  sortedRanks.forEach((colRank, colIdx) => {
    const list = cols.get(colRank)!;
    list.sort((a, b) => {
      // 根节点置顶醒目位置
      if (a.id === rootId) return -1;
      if (b.id === rootId) return 1;
      // 其次按上游邻居平均重心排序减少交叉
      const avgParent = (id: string) => {
        const ps = (inAdj.get(id) || []).filter((p) => yIndexMap.has(p));
        if (ps.length === 0) return 0;
        return ps.reduce((sum, p) => sum + (yIndexMap.get(p) || 0), 0) / ps.length;
      };
      const diff = avgParent(a.id) - avgParent(b.id);
      if (Math.abs(diff) > 0.01) return diff;
      // 同重心时按对象类型聚在一起
      if (a.object_type_id !== b.object_type_id) {
        return a.object_type_id.localeCompare(b.object_type_id);
      }
      return a.title.localeCompare(b.title);
    });

    const totalH = (list.length - 1) * ROW_Y_STEP;
    list.forEach((n, rowIdx) => {
      const y = rowIdx * ROW_Y_STEP - totalH / 2;
      pos.set(n.id, { x: colIdx * COL_X_STEP, y });
      yIndexMap.set(n.id, y);
    });
  });

  return pos;
}

/**
 * 布局算法 B（焦点居中）：
 * 当前节点居于中心，入边上游排在左侧，出边下游排在右侧，避免所有邻居全挤向单边
 */
function computeFocusLayout(
  nodesData: ObjectOut[],
  edgesData: LinkOut[],
  rootId?: string
): Map<string, { x: number; y: number }> {
  const pos = new Map<string, { x: number; y: number }>();
  if (nodesData.length === 0) return pos;

  const anchor = rootId || nodesData[0].id;
  const nodeIds = new Set(nodesData.map((n) => n.id));
  const outAdj = new Map<string, string[]>();
  const inAdj = new Map<string, string[]>();
  nodesData.forEach((n) => {
    outAdj.set(n.id, []);
    inAdj.set(n.id, []);
  });
  edgesData.forEach((e) => {
    if (nodeIds.has(e.source_object_id) && nodeIds.has(e.target_object_id)) {
      outAdj.get(e.source_object_id)!.push(e.target_object_id);
      inAdj.get(e.target_object_id)!.push(e.source_object_id);
    }
  });

  // 有符号列偏移：anchor=0，直接指向 anchor 的上游=-1，anchor 指向的下游=+1
  const colOf = new Map<string, number>([[anchor, 0]]);
  const queue: string[] = [anchor];
  while (queue.length > 0) {
    const curr = queue.shift()!;
    const c = colOf.get(curr) || 0;
    for (const nxt of outAdj.get(curr) || []) {
      if (!colOf.has(nxt)) {
        colOf.set(nxt, c + 1);
        queue.push(nxt);
      }
    }
    for (const prev of inAdj.get(curr) || []) {
      if (!colOf.has(prev)) {
        colOf.set(prev, c - 1);
        queue.push(prev);
      }
    }
  }
  nodesData.forEach((n) => {
    if (!colOf.has(n.id)) colOf.set(n.id, 1);
  });

  const cols = new Map<number, ObjectOut[]>();
  nodesData.forEach((n) => {
    const c = colOf.get(n.id) || 0;
    if (!cols.has(c)) cols.set(c, []);
    cols.get(c)!.push(n);
  });

  const COL_X_STEP = 390;
  const ROW_Y_STEP = 152;
  Array.from(cols.entries())
    .sort(([a], [b]) => a - b)
    .forEach(([c, list]) => {
      list.sort((a, b) => {
        if (a.id === anchor) return -1;
        if (b.id === anchor) return 1;
        if (a.object_type_id !== b.object_type_id) {
          return a.object_type_id.localeCompare(b.object_type_id);
        }
        return a.title.localeCompare(b.title);
      });
      const totalH = (list.length - 1) * ROW_Y_STEP;
      list.forEach((n, idx) => {
        pos.set(n.id, { x: c * COL_X_STEP, y: idx * ROW_Y_STEP - totalH / 2 });
      });
    });

  return pos;
}

/** 按起终点相对几何方位自动选最优连接端口 */
function pickHandles(
  srcPos: { x: number; y: number },
  tgtPos: { x: number; y: number }
): { sourceHandle: string; targetHandle: string } {
  const dx = tgtPos.x - srcPos.x;
  const dy = tgtPos.y - srcPos.y;
  if (dx > 60) return { sourceHandle: "src-right", targetHandle: "tgt-left" };
  if (dx < -60) return { sourceHandle: "src-left", targetHandle: "tgt-right" };
  if (dy >= 0) return { sourceHandle: "src-bottom", targetHandle: "tgt-top" };
  return { sourceHandle: "src-top", targetHandle: "tgt-bottom" };
}

interface InstanceSubgraphProps {
  rootId?: string;
  nodesData: ObjectOut[];
  edgesData: LinkOut[];
  objectTypes: ObjectTypeOut[];
  linkTypes: LinkTypeOut[];
  onRecenter?: (objectId: string) => void;
  onInspectObject?: (obj: ObjectOut) => void;
}

function InstanceSubgraphInner({
  rootId,
  nodesData,
  edgesData,
  objectTypes,
  linkTypes,
  onRecenter,
  onInspectObject,
}: InstanceSubgraphProps) {
  const { theme } = useThemeStore();
  const { fitView } = useReactFlow();

  const [layoutMode, setLayoutMode] = useState<LayoutMode>("hierarchy");
  const [showAllLabels, setShowAllLabels] = useState(() => edgesData.length <= 6);
  const [activeLinkTypeFilter, setActiveLinkTypeFilter] = useState<string | null>(null);
  const [hoveredNodeId, setHoveredNodeId] = useState<string | null>(null);
  const [hoveredEdgeId, setHoveredEdgeId] = useState<string | null>(null);
  const [selectedObj, setSelectedObj] = useState<ObjectOut | null>(null);

  // 图大小变化时智能更新默认标签策略：边少时常显，边多时靠图例+悬停高亮保持画面极度清爽
  useEffect(() => {
    setShowAllLabels(edgesData.length <= 6);
    setSelectedObj(null);
    setActiveLinkTypeFilter(null);
  }, [rootId, edgesData.length]);

  const otMap = useMemo(
    () => new Map(objectTypes.map((ot) => [ot.id, ot])),
    [objectTypes]
  );
  const ltMap = useMemo(
    () => new Map(linkTypes.map((lt) => [lt.id, lt])),
    [linkTypes]
  );

  // 统计当前子图中出现的各类 LinkType 供顶部图例与筛选
  const linkLegend = useMemo(() => {
    const counts = new Map<string, number>();
    edgesData.forEach((e) => {
      counts.set(e.link_type_id, (counts.get(e.link_type_id) || 0) + 1);
    });
    return Array.from(counts.entries()).map(([ltId, count]) => {
      const lt = ltMap.get(ltId);
      const code = lt?.code || ltId;
      return {
        id: ltId,
        name: lt?.name || lt?.code || "关联",
        color: getLinkColor(code),
        count,
      };
    });
  }, [edgesData, ltMap]);

  // 计算当前聚焦点（悬停优先，其次选中）
  const focusNodeId = hoveredNodeId || selectedObj?.id || null;

  const { nodes, edges } = useMemo(() => {
    if (nodesData.length === 0) return { nodes: [], edges: [] };

    const visibleEdges = activeLinkTypeFilter
      ? edgesData.filter((e) => e.link_type_id === activeLinkTypeFilter)
      : edgesData;

    const positions =
      layoutMode === "hierarchy"
        ? computeHierarchyLayout(nodesData, edgesData, rootId)
        : computeFocusLayout(nodesData, edgesData, rootId);

    // 邻接聚焦集合
    const neighborNodes = new Set<string>();
    const activeEdgeIds = new Set<string>();
    if (focusNodeId) {
      neighborNodes.add(focusNodeId);
      visibleEdges.forEach((e) => {
        if (e.source_object_id === focusNodeId || e.target_object_id === focusNodeId) {
          activeEdgeIds.add(e.id);
          neighborNodes.add(e.source_object_id);
          neighborNodes.add(e.target_object_id);
        }
      });
    } else if (hoveredEdgeId) {
      const he = visibleEdges.find((e) => e.id === hoveredEdgeId);
      if (he) {
        activeEdgeIds.add(he.id);
        neighborNodes.add(he.source_object_id);
        neighborNodes.add(he.target_object_id);
      }
    }
    const isSpotlight = Boolean(focusNodeId || hoveredEdgeId);

    const rfNodes: Node<InstanceNodeData>[] = nodesData.map((obj) => {
      const ot = otMap.get(obj.object_type_id);
      const p = positions.get(obj.id) || { x: 0, y: 0 };
      const inFocus = !isSpotlight || neighborNodes.has(obj.id);
      return {
        id: obj.id,
        type: "instanceNode",
        position: p,
        data: {
          obj,
          typeName: ot?.name || "对象",
          typeCode: ot?.code || "object",
          isRoot: obj.id === rootId,
          dimmed: isSpotlight && !inFocus,
          highlighted: isSpotlight && inFocus,
        },
      };
    });

    // 同一起点发出的多条边沿曲线 t 错峰摆放标签，彻底防止标签重叠
    const outCounter = new Map<string, number>();
    const outTotal = new Map<string, number>();
    visibleEdges.forEach((e) => {
      outTotal.set(e.source_object_id, (outTotal.get(e.source_object_id) || 0) + 1);
    });

    const nodeSet = new Set(nodesData.map((n) => n.id));
    const ratios = [0.36, 0.52, 0.66, 0.44, 0.58];

    const rfEdges: Edge<RelationEdgeData>[] = visibleEdges
      .filter((e) => nodeSet.has(e.source_object_id) && nodeSet.has(e.target_object_id))
      .map((e) => {
        const lt = ltMap.get(e.link_type_id);
        const color = getLinkColor(lt?.code || e.link_type_id);
        const srcPos = positions.get(e.source_object_id) || { x: 0, y: 0 };
        const tgtPos = positions.get(e.target_object_id) || { x: 0, y: 0 };
        const { sourceHandle, targetHandle } = pickHandles(srcPos, tgtPos);

        const idxInSrc = outCounter.get(e.source_object_id) || 0;
        outCounter.set(e.source_object_id, idxInSrc + 1);
        const totalForSrc = outTotal.get(e.source_object_id) || 1;
        const labelRatio =
          totalForSrc <= 1 ? 0.5 : ratios[idxInSrc % ratios.length];

        const highlighted = isSpotlight && activeEdgeIds.has(e.id);
        const dimmed = isSpotlight && !activeEdgeIds.has(e.id);

        return {
          id: e.id,
          source: e.source_object_id,
          target: e.target_object_id,
          sourceHandle,
          targetHandle,
          type: "relationEdge",
          animated: highlighted,
          zIndex: highlighted ? 10 : 0,
          markerEnd: {
            type: MarkerType.ArrowClosed,
            width: 16,
            height: 16,
            color,
          },
          data: {
            label: lt?.name || lt?.code || "关联",
            linkTypeId: e.link_type_id,
            color,
            dimmed,
            highlighted,
            showLabel: showAllLabels,
            labelRatio,
          },
        };
      });

    return { nodes: rfNodes, edges: rfEdges };
  }, [
    nodesData,
    edgesData,
    rootId,
    otMap,
    ltMap,
    layoutMode,
    showAllLabels,
    activeLinkTypeFilter,
    focusNodeId,
    hoveredEdgeId,
  ]);

  // 切换跳数、焦点节点或布局模式时自动丝滑居中适配整个视口
  useEffect(() => {
    const timer = setTimeout(() => {
      fitView({ padding: 0.2, duration: 240 });
    }, 30);
    return () => clearTimeout(timer);
  }, [rootId, nodesData.length, edgesData.length, layoutMode, fitView]);

  return (
    <div className="relative h-full w-full rounded-xl border border-border overflow-hidden bg-background">
      {/* 顶部悬浮工具栏：布局模式切换 + 关系色系图例筛选 + 标签开关 + 居中 */}
      <div className="absolute left-3 right-3 top-3 z-10 flex items-center justify-between gap-2 flex-wrap pointer-events-none">
        {/* 左侧：布局模式 & 居中 */}
        <div className="flex items-center gap-1.5 pointer-events-auto rounded-lg border border-border bg-card/92 backdrop-blur p-1 shadow-sm">
          <button
            type="button"
            onClick={() => setLayoutMode("hierarchy")}
            className={cn(
              "flex items-center gap-1 rounded-md px-2 py-1 text-[11px] font-medium transition-colors",
              layoutMode === "hierarchy"
                ? "bg-primary text-primary-foreground shadow-sm"
                : "text-muted-foreground hover:bg-accent hover:text-foreground"
            )}
            title="按真实业务关系流向自动分层排布（无反向回环）"
          >
            <GitFork className="h-3 w-3" />
            层次拓扑
          </button>
          <button
            type="button"
            onClick={() => setLayoutMode("focus")}
            className={cn(
              "flex items-center gap-1 rounded-md px-2 py-1 text-[11px] font-medium transition-colors",
              layoutMode === "focus"
                ? "bg-primary text-primary-foreground shadow-sm"
                : "text-muted-foreground hover:bg-accent hover:text-foreground"
            )}
            title="当前节点居中，上游放左、下游放右"
          >
            <Radar className="h-3 w-3" />
            焦点居中
          </button>
          <div className="h-4 w-px bg-border mx-0.5" />
          <button
            type="button"
            onClick={() => setShowAllLabels((v) => !v)}
            className={cn(
              "flex items-center gap-1 rounded-md px-2 py-1 text-[11px] font-medium transition-colors",
              showAllLabels
                ? "bg-accent text-foreground"
                : "text-muted-foreground hover:bg-accent hover:text-foreground"
            )}
            title="切换常显全部关系文字，或仅悬停/选中时高亮显示"
          >
            {showAllLabels ? <Eye className="h-3 w-3" /> : <EyeOff className="h-3 w-3" />}
            {showAllLabels ? "全部标签" : "悬停显标签"}
          </button>
          <button
            type="button"
            onClick={() => fitView({ padding: 0.2, duration: 240 })}
            className="rounded-md p-1 text-muted-foreground hover:bg-accent hover:text-foreground transition-colors"
            title="自适应居中画布"
          >
            <Maximize2 className="h-3.5 w-3.5" />
          </button>
        </div>

        {/* 右侧：可点击筛选的关系色系图例 */}
        {linkLegend.length > 0 && (
          <div className="flex items-center gap-1 flex-wrap pointer-events-auto rounded-lg border border-border bg-card/92 backdrop-blur px-2 py-1 shadow-sm">
            {linkLegend.map((item) => {
              const active = activeLinkTypeFilter === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() =>
                    setActiveLinkTypeFilter((curr) => (curr === item.id ? null : item.id))
                  }
                  className={cn(
                    "inline-flex items-center gap-1.5 rounded-md px-2 py-0.5 text-[11px] transition-all border",
                    active
                      ? "border-primary bg-primary/10 text-foreground font-medium"
                      : activeLinkTypeFilter
                        ? "border-transparent text-muted-foreground opacity-45 hover:opacity-100"
                        : "border-transparent text-foreground/85 hover:bg-accent"
                  )}
                  title="点击仅查看该类关系连线，再次点击恢复全部"
                >
                  <span
                    className="h-2 w-2 rounded-full shrink-0"
                    style={{ backgroundColor: item.color }}
                  />
                  <span>{item.name}</span>
                  <span className="font-mono text-[10px] text-muted-foreground">
                    {item.count}
                  </span>
                </button>
              );
            })}
          </div>
        )}
      </div>

      <ReactFlow
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        edgeTypes={edgeTypes}
        colorMode={theme}
        minZoom={0.25}
        maxZoom={1.8}
        fitView
        fitViewOptions={{ padding: 0.2 }}
        onNodeMouseEnter={(_, node) => setHoveredNodeId(node.id)}
        onNodeMouseLeave={() => setHoveredNodeId(null)}
        onEdgeMouseEnter={(_, edge) => setHoveredEdgeId(edge.id)}
        onEdgeMouseLeave={() => setHoveredEdgeId(null)}
        onNodeClick={(_, node) => {
          setSelectedObj((node.data as InstanceNodeData).obj);
        }}
        onPaneClick={() => {
          setSelectedObj(null);
        }}
      >
        <Background
          variant={BackgroundVariant.Dots}
          gap={20}
          size={1}
          color={theme === "dark" ? "#334155" : "#cbd5e1"}
        />
        <Controls />
      </ReactFlow>

      {/* 底部交互小提示 */}
      {!selectedObj && (
        <div className="pointer-events-none absolute bottom-3 right-3 z-10 rounded-md border border-border/80 bg-card/85 backdrop-blur px-2.5 py-1 text-[10px] text-muted-foreground">
          悬停节点可聚焦关联关系 · 点击右上角图例可过滤关系类型
        </div>
      )}

      {/* 右下角节点快捷操作浮卡 */}
      {selectedObj && (
        <div className="absolute bottom-3 right-3 z-20 w-72 rounded-xl border border-border bg-card/95 backdrop-blur p-3 shadow-lg">
          <div className="flex items-start justify-between gap-2">
            <div className="min-w-0">
              <div className="text-[10px] font-mono text-muted-foreground">
                {otMap.get(selectedObj.object_type_id)?.name || "实例"} · v{selectedObj.version}
              </div>
              <div className="text-xs font-semibold truncate mt-0.5">
                {selectedObj.title}
              </div>
            </div>
            {selectedObj.state && (
              <Badge variant="outline" className="text-[10px] shrink-0">
                {selectedObj.state}
              </Badge>
            )}
          </div>
          <div className="mt-2.5 flex items-center gap-2">
            {onRecenter && selectedObj.id !== rootId && (
              <Button
                size="xs"
                variant="outline"
                className="flex-1"
                onClick={() => onRecenter(selectedObj.id)}
              >
                <Crosshair className="h-3 w-3" />
                以此为中心展开
              </Button>
            )}
            {onInspectObject && (
              <Button
                size="xs"
                className="flex-1"
                onClick={() => onInspectObject(selectedObj)}
              >
                <ExternalLink className="h-3 w-3" />
                查看详情
              </Button>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

export function InstanceSubgraph(props: InstanceSubgraphProps) {
  return (
    <ReactFlowProvider>
      <InstanceSubgraphInner {...props} />
    </ReactFlowProvider>
  );
}
