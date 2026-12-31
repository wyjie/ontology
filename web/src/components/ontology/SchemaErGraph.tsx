import {
  Background,
  BackgroundVariant,
  Controls,
  type Edge,
  Handle,
  MarkerType,
  MiniMap,
  type Node,
  type NodeProps,
  Position,
  ReactFlow,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { Boxes, Sparkles } from "lucide-react";
import { useMemo } from "react";
import { Badge } from "@/components/ui/badge";
import { cn, getTypeColor } from "@/lib/utils";
import { useThemeStore } from "@/stores/themeStore";
import type { LinkTypeOut, ObjectTypeOut } from "@/types/ontology";

interface ErNodeData extends Record<string, unknown> {
  objectType: ObjectTypeOut;
}

function EntityCardNode({ data }: NodeProps<Node<ErNodeData>>) {
  const ot = data.objectType;
  const color = getTypeColor(ot.code);
  const previewProps = ot.properties_schema.slice(0, 6);

  return (
    <div className="w-[248px] rounded-xl border border-border bg-card shadow-md overflow-hidden transition-shadow hover:shadow-lg">
      <Handle
        type="target"
        position={Position.Left}
        className="!h-2.5 !w-2.5 !bg-primary !border-2 !border-card"
      />
      <Handle
        type="source"
        position={Position.Right}
        className="!h-2.5 !w-2.5 !bg-primary !border-2 !border-card"
      />

      {/* 顶部色条与标题 */}
      <div className={cn("px-3 py-2.5 border-b border-border flex items-center justify-between", color.bg)}>
        <div className="min-w-0">
          <div className="flex items-center gap-1.5">
            <span className={cn("h-2 w-2 rounded-full shrink-0", color.dot)} />
            <span className="text-xs font-semibold truncate text-foreground">
              {ot.name}
            </span>
          </div>
          <div className="font-mono text-[10px] text-muted-foreground truncate mt-0.5">
            {ot.code}
          </div>
        </div>
        <div className="flex items-center gap-1 shrink-0">
          {ot.embedding_config?.enabled && (
            <span
              title="已启用向量语义索引"
              className="flex h-5 w-5 items-center justify-center rounded bg-card/80 text-primary"
            >
              <Sparkles className="h-3 w-3" />
            </span>
          )}
          <Badge variant="secondary" className="text-[10px]">
            {ot.properties_schema.length} 字段
          </Badge>
        </div>
      </div>

      {/* 属性列表预览 */}
      <div className="divide-y divide-border/50 px-3 py-1.5 text-[11px]">
        {previewProps.length === 0 ? (
          <div className="py-2 text-center text-muted-foreground">暂无属性定义</div>
        ) : (
          previewProps.map((p) => (
            <div key={p.name} className="flex items-center justify-between py-1 gap-2">
              <div className="truncate text-foreground/90">
                <span className="font-medium">{p.label}</span>
                {p.required && <span className="text-rose-500 ml-0.5">*</span>}
              </div>
              <span className="font-mono text-[10px] text-muted-foreground shrink-0">
                {p.type}
              </span>
            </div>
          ))
        )}
        {ot.properties_schema.length > 6 && (
          <div className="py-1 text-center text-[10px] text-muted-foreground">
            + 其余 {ot.properties_schema.length - 6} 个属性
          </div>
        )}
      </div>

      {ot.state_config && (
        <div className="border-t border-border bg-muted/40 px-3 py-1.5 flex items-center justify-between text-[10px] text-muted-foreground">
          <span>状态机：{ot.state_config.field}</span>
          <span className="font-mono">init={ot.state_config.initial}</span>
        </div>
      )}
    </div>
  );
}

const nodeTypes = { entityCard: EntityCardNode };

const CARDINALITY_LABEL: Record<string, string> = {
  one_to_one: "1 : 1",
  one_to_many: "1 : N",
  many_to_many: "N : N",
};

interface SchemaErGraphProps {
  objectTypes: ObjectTypeOut[];
  linkTypes: LinkTypeOut[];
  onSelectObjectType?: (ot: ObjectTypeOut) => void;
}

export function SchemaErGraph({
  objectTypes,
  linkTypes,
  onSelectObjectType,
}: SchemaErGraphProps) {
  const { theme } = useThemeStore();

  const { nodes, edges } = useMemo(() => {
    // 基于拓扑层级做简洁 DAG 排布（入度为 0 的排在左侧，逐层向右展开）
    const inDegree = new Map<string, number>();
    const adj = new Map<string, string[]>();
    objectTypes.forEach((ot) => {
      inDegree.set(ot.id, 0);
      adj.set(ot.id, []);
    });

    linkTypes.forEach((lt) => {
      if (adj.has(lt.source_type_id) && inDegree.has(lt.target_type_id)) {
        if (lt.source_type_id !== lt.target_type_id) {
          adj.get(lt.source_type_id)!.push(lt.target_type_id);
          inDegree.set(lt.target_type_id, (inDegree.get(lt.target_type_id) || 0) + 1);
        }
      }
    });

    // 保存原始入度，供后续右拉孤立分支源点消除跨列飞线
    const origInDegree = new Map(inDegree);

    const layerOf = new Map<string, number>();
    const queue: string[] = [];
    objectTypes.forEach((ot) => {
      if ((inDegree.get(ot.id) || 0) === 0) {
        layerOf.set(ot.id, 0);
        queue.push(ot.id);
      }
    });

    let safety = 0;
    while (queue.length > 0 && safety < 200) {
      safety++;
      const curr = queue.shift()!;
      const currLayer = layerOf.get(curr) || 0;
      for (const nxt of adj.get(curr) || []) {
        const nextLayer = Math.max(layerOf.get(nxt) ?? 0, currLayer + 1);
        layerOf.set(nxt, nextLayer);
        inDegree.set(nxt, (inDegree.get(nxt) || 1) - 1);
        if ((inDegree.get(nxt) || 0) <= 0) {
          queue.push(nxt);
        }
      }
    }

    // 环路或孤立节点兜底
    objectTypes.forEach((ot, idx) => {
      if (!layerOf.has(ot.id)) layerOf.set(ot.id, idx % 2);
    });

    // 无入度分支源点（如直接指向 house 的 employee）右拉到 min(子节点层级)-1，消除跨列长边
    objectTypes.forEach((ot) => {
      if ((origInDegree.get(ot.id) || 0) === 0) {
        const children = adj.get(ot.id) || [];
        if (children.length > 0) {
          const minChild = Math.min(...children.map((cid) => layerOf.get(cid) ?? 1));
          if (minChild > 0) layerOf.set(ot.id, minChild - 1);
        }
      }
    });

    const columns = new Map<number, ObjectTypeOut[]>();
    objectTypes.forEach((ot) => {
      const col = layerOf.get(ot.id) || 0;
      if (!columns.has(col)) columns.set(col, []);
      columns.get(col)!.push(ot);
    });

    const rfNodes: Node<ErNodeData>[] = [];
    Array.from(columns.entries())
      .sort(([a], [b]) => a - b)
      .forEach(([colIdx, list]) => {
        const totalH = (list.length - 1) * 300;
        list.forEach((ot, rowIdx) => {
          rfNodes.push({
            id: ot.id,
            type: "entityCard",
            position: {
              x: colIdx * 400 + 40,
              y: rowIdx * 300 - totalH / 2 + 180,
            },
            data: { objectType: ot },
          });
        });
      });

    const rfEdges: Edge[] = linkTypes
      .filter(
        (lt) =>
          objectTypes.some((o) => o.id === lt.source_type_id) &&
          objectTypes.some((o) => o.id === lt.target_type_id)
      )
      .map((lt) => ({
        id: lt.id,
        source: lt.source_type_id,
        target: lt.target_type_id,
        type: "default",
        animated: lt.status === "active",
        label: `${lt.name} (${CARDINALITY_LABEL[lt.cardinality] || lt.cardinality})`,
        labelStyle: {
          fontSize: 11,
          fontWeight: 500,
          fill: theme === "dark" ? "#e2e8f0" : "#1e293b",
        },
        labelBgStyle: {
          fill: theme === "dark" ? "#1e293b" : "#ffffff",
          fillOpacity: 0.94,
        },
        labelBgPadding: [8, 4] as [number, number],
        labelBgBorderRadius: 6,
        style: {
          stroke: theme === "dark" ? "#60a5fa" : "#2563eb",
          strokeWidth: 1.85,
        },
        markerEnd: {
          type: MarkerType.ArrowClosed,
          color: theme === "dark" ? "#60a5fa" : "#2563eb",
        },
      }));

    return { nodes: rfNodes, edges: rfEdges };
  }, [objectTypes, linkTypes, theme]);

  if (objectTypes.length === 0) {
    return (
      <div className="flex h-full items-center justify-center text-xs text-muted-foreground">
        <div className="flex flex-col items-center gap-2">
          <Boxes className="h-8 w-8 opacity-40" />
          <span>暂无对象类型，请先在「对象类型」页签中创建本体模型</span>
        </div>
      </div>
    );
  }

  return (
    <div className="h-full w-full rounded-xl border border-border overflow-hidden bg-background">
      <ReactFlow
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        colorMode={theme}
        fitView
        fitViewOptions={{ padding: 0.2 }}
        onNodeClick={(_, node) => {
          const ot = (node.data as ErNodeData).objectType;
          onSelectObjectType?.(ot);
        }}
      >
        <Background
          variant={BackgroundVariant.Dots}
          gap={20}
          size={1}
          color={theme === "dark" ? "#334155" : "#cbd5e1"}
        />
        <Controls />
        <MiniMap
          pannable
          zoomable
          nodeColor={(n) => {
            const ot = (n.data as ErNodeData | undefined)?.objectType;
            return ot ? getTypeColor(ot.code).accent : "#3b82f6";
          }}
        />
      </ReactFlow>
    </div>
  );
}
