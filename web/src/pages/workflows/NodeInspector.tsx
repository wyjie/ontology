import { Code2, Plus, SlidersHorizontal, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input, Label, Textarea } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { cn } from "@/lib/utils";
import { DOC_TYPE_LABELS, type DocType } from "@/types/knowledge";
import type { ActionTypeOut, ObjectTypeOut } from "@/types/ontology";
import type { GraphEdge, GraphNode } from "@/types/workflow";
import { NODE_TYPE_META } from "./workflowTemplates";

interface NodeInspectorProps {
  selectedNode: GraphNode | null;
  selectedEdge: (GraphEdge & { id: string }) | null;
  sourceNodeOfEdge: GraphNode | null;
  objectTypes: ObjectTypeOut[];
  actionTypes: ActionTypeOut[];
  isAdmin: boolean;
  onUpdateNode: (nodeId: string, updater: (node: GraphNode) => GraphNode) => void;
  onDeleteNode: (nodeId: string) => void;
  onUpdateEdge: (edgeId: string, conditionKey: string | null) => void;
  onDeleteEdge: (edgeId: string) => void;
}

const COND_OPS = [
  { value: "eq", label: "等于 (eq)" },
  { value: "ne", label: "不等于 (ne)" },
  { value: "gt", label: "大于 (gt)" },
  { value: "gte", label: "大于等于 (gte)" },
  { value: "lt", label: "小于 (lt)" },
  { value: "lte", label: "小于等于 (lte)" },
  { value: "contains", label: "包含 (contains)" },
  { value: "truthy", label: "为真 (truthy)" },
  { value: "falsy", label: "为假 (falsy)" },
];

export function NodeInspector({
  selectedNode,
  selectedEdge,
  sourceNodeOfEdge,
  objectTypes,
  actionTypes,
  isAdmin,
  onUpdateNode,
  onDeleteNode,
  onUpdateEdge,
  onDeleteEdge,
}: NodeInspectorProps) {
  const [jsonMode, setJsonMode] = useState(false);
  const [jsonText, setJsonText] = useState("");
  const [jsonError, setJsonError] = useState<string | null>(null);

  useEffect(() => {
    if (selectedNode) {
      setJsonText(JSON.stringify(selectedNode.config || {}, null, 2));
      setJsonError(null);
    }
  }, [selectedNode?.id, jsonMode]);

  // ---------------- 选中连线时的检查器 ----------------
  if (selectedEdge && !selectedNode) {
    const srcType = sourceNodeOfEdge?.type;
    const isApprovalBranch =
      srcType === "human_approval" || srcType === "ontology_action";
    const condCases =
      srcType === "condition" && Array.isArray(sourceNodeOfEdge?.config?.cases)
        ? (sourceNodeOfEdge.config.cases as { route?: string }[])
        : [];
    const suggestedKeys = isApprovalBranch
      ? ["approved", "rejected", "default"]
      : srcType === "condition"
        ? Array.from(
            new Set([
              ...condCases.map((c) => String(c.route || "")).filter(Boolean),
              String(sourceNodeOfEdge?.config?.default_route || "default"),
            ])
          )
        : [];

    return (
      <div className="flex h-full flex-col overflow-hidden">
        <div className="border-b border-border px-4 py-3 flex items-center justify-between shrink-0">
          <div>
            <div className="text-xs font-semibold">连线路由配置</div>
            <div className="font-mono text-[10px] text-muted-foreground mt-0.5">
              {selectedEdge.source} → {selectedEdge.target}
            </div>
          </div>
          {isAdmin && (
            <Button
              size="icon"
              variant="ghost"
              className="h-7 w-7 text-muted-foreground hover:text-destructive"
              onClick={() => onDeleteEdge(selectedEdge.id)}
              title="删除连线"
            >
              <Trash2 className="h-3.5 w-3.5" />
            </Button>
          )}
        </div>

        <div className="flex-1 overflow-y-auto p-4 space-y-4 text-xs">
          <div className="space-y-1.5">
            <Label>分支路由标识 (condition_key)</Label>
            <Input
              disabled={!isAdmin}
              value={selectedEdge.condition_key || ""}
              onChange={(e) =>
                onUpdateEdge(selectedEdge.id, e.target.value.trim() || null)
              }
              placeholder="普通顺序连线留空；条件/审批分支填写路由名"
              className="font-mono text-xs"
            />
            <p className="text-[11px] text-muted-foreground leading-relaxed">
              当起点为 <code className="font-mono">condition</code>、
              <code className="font-mono">human_approval</code> 或{" "}
              <code className="font-mono">ontology_action</code> 节点时，填写{" "}
              <code className="font-mono">condition_key</code> 将自动编译为 LangGraph 条件路由边。
            </p>
          </div>

          {suggestedKeys.length > 0 && isAdmin && (
            <div className="space-y-1.5">
              <Label>快捷填充路由 Key</Label>
              <div className="flex flex-wrap gap-1.5">
                {suggestedKeys.map((k) => (
                  <button
                    key={k}
                    type="button"
                    onClick={() => onUpdateEdge(selectedEdge.id, k)}
                    className={cn(
                      "rounded-md border px-2 py-1 font-mono text-[11px] transition-colors",
                      selectedEdge.condition_key === k
                        ? "border-primary bg-primary/15 text-primary font-medium"
                        : "border-border bg-card hover:bg-accent"
                    )}
                  >
                    {k}
                  </button>
                ))}
                <button
                  type="button"
                  onClick={() => onUpdateEdge(selectedEdge.id, null)}
                  className="rounded-md border border-border bg-card px-2 py-1 text-[11px] text-muted-foreground hover:bg-accent"
                >
                  清空（普通边）
                </button>
              </div>
            </div>
          )}
        </div>
      </div>
    );
  }

  // ---------------- 未选中任何元素 ----------------
  if (!selectedNode) {
    return (
      <div className="flex h-full flex-col items-center justify-center p-6 text-center text-xs text-muted-foreground space-y-2">
        <SlidersHorizontal className="h-7 w-7 opacity-35" />
        <div className="font-medium text-foreground/80">画布属性检查器</div>
        <p className="leading-relaxed">
          点击画布中的任意节点或连线即可编辑其名称、提示词、本体参数映射或条件分支路由；支持变量语法{" "}
          <code className="font-mono bg-muted px-1 rounded">{"{{input.xxx}}"}</code> 与{" "}
          <code className="font-mono bg-muted px-1 rounded">{"{{vars.xxx}}"}</code>。
        </p>
      </div>
    );
  }

  const meta = NODE_TYPE_META[selectedNode.type];
  const cfg = selectedNode.config || {};

  const patchConfig = (patch: Record<string, unknown>) => {
    if (!isAdmin) return;
    onUpdateNode(selectedNode.id, (n) => ({
      ...n,
      config: { ...(n.config || {}), ...patch },
    }));
  };

  const applyRawJson = (text: string) => {
    setJsonText(text);
    try {
      const parsed = JSON.parse(text);
      if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
        setJsonError("config 必须是 JSON 对象");
        return;
      }
      setJsonError(null);
      onUpdateNode(selectedNode.id, (n) => ({ ...n, config: parsed }));
    } catch (err) {
      setJsonError(err instanceof Error ? err.message : "JSON 语法错误");
    }
  };

  const selectedAction = actionTypes.find((a) => a.code === cfg.action_code);

  return (
    <div className="flex h-full flex-col overflow-hidden">
      {/* 顶部标题栏 */}
      <div className="border-b border-border px-4 py-3 flex items-center justify-between gap-2 shrink-0">
        <div className="min-w-0">
          <div className="flex items-center gap-1.5">
            <span className={cn("h-2 w-2 rounded-full shrink-0", meta.dotClass)} />
            <span className="text-xs font-semibold truncate">{meta.label}</span>
          </div>
          <div className="font-mono text-[10px] text-muted-foreground truncate mt-0.5">
            id: {selectedNode.id}
          </div>
        </div>

        <div className="flex items-center gap-1 shrink-0">
          <Button
            size="xs"
            variant="outline"
            onClick={() => setJsonMode((m) => !m)}
            title="切换可视化表单 / JSON 配置"
          >
            {jsonMode ? (
              <>
                <SlidersHorizontal className="h-3 w-3" />
                表单
              </>
            ) : (
              <>
                <Code2 className="h-3 w-3" />
                JSON
              </>
            )}
          </Button>
          {isAdmin && selectedNode.type !== "start" && (
            <Button
              size="icon"
              variant="ghost"
              className="h-7 w-7 text-muted-foreground hover:text-destructive"
              onClick={() => onDeleteNode(selectedNode.id)}
              title="删除节点"
            >
              <Trash2 className="h-3.5 w-3.5" />
            </Button>
          )}
        </div>
      </div>

      {/* 检查器内容区 */}
      <div className="flex-1 overflow-y-auto p-4 space-y-4 text-xs">
        <div className="space-y-1.5">
          <Label>节点名称</Label>
          <Input
            disabled={!isAdmin}
            value={selectedNode.name}
            onChange={(e) =>
              onUpdateNode(selectedNode.id, (n) => ({ ...n, name: e.target.value }))
            }
            className="h-8 text-xs"
          />
        </div>

        {jsonMode ? (
          <div className="space-y-1.5">
            <Label>节点配置 (config JSON)</Label>
            <Textarea
              disabled={!isAdmin}
              value={jsonText}
              onChange={(e) => applyRawJson(e.target.value)}
              className="font-mono text-[11px] min-h-[300px] leading-relaxed"
            />
            {jsonError && (
              <p className="text-[11px] text-rose-500">{jsonError}</p>
            )}
          </div>
        ) : (
          <div className="space-y-4">
            {/* START：支持显式定义流程入参 Schema */}
            {selectedNode.type === "start" && (
              <div className="space-y-3">
                <div className="rounded-lg border border-border bg-muted/30 p-2.5 text-[11px] text-muted-foreground leading-relaxed">
                  在这里定义的入参将在「流程运行页」自动生成业务表单（支持绑定本体实例下拉选择器）；下游节点通过{" "}
                  <code className="font-mono text-foreground">{"{{input.字段名}}"}</code> 引用。若留空，运行页将自动扫描画布占位符生成表单。
                </div>

                <div className="flex items-center justify-between">
                  <Label>流程入参定义 (input_fields)</Label>
                  {isAdmin && (
                    <Button
                      type="button"
                      size="xs"
                      variant="outline"
                      onClick={() => {
                        const list = Array.isArray(cfg.input_fields)
                          ? [...(cfg.input_fields as Record<string, unknown>[])]
                          : [];
                        list.push({
                          name: `param_${list.length + 1}`,
                          label: `参数 ${list.length + 1}`,
                          type: "string",
                          required: true,
                          default: "",
                        });
                        patchConfig({ input_fields: list });
                      }}
                    >
                      <Plus className="h-3 w-3" />
                      添加入参
                    </Button>
                  )}
                </div>

                {(Array.isArray(cfg.input_fields)
                  ? (cfg.input_fields as Record<string, unknown>[])
                  : []
                ).map((field, idx) => {
                  const updateField = (patch: Record<string, unknown>) => {
                    const list = [...(cfg.input_fields as Record<string, unknown>[])];
                    list[idx] = { ...list[idx], ...patch };
                    patchConfig({ input_fields: list });
                  };
                  return (
                    <div
                      key={idx}
                      className="rounded-lg border border-border bg-muted/20 p-2.5 space-y-2"
                    >
                      <div className="grid grid-cols-12 gap-1.5 items-center">
                        <Input
                          disabled={!isAdmin}
                          value={String(field.name || "")}
                          onChange={(e) => updateField({ name: e.target.value })}
                          placeholder="字段名 (house_id)"
                          className="col-span-5 h-7 text-[11px] font-mono"
                        />
                        <Input
                          disabled={!isAdmin}
                          value={String(field.label || "")}
                          onChange={(e) => updateField({ label: e.target.value })}
                          placeholder="中文名称"
                          className="col-span-5 h-7 text-[11px]"
                        />
                        <div className="col-span-2 flex justify-end">
                          {isAdmin && (
                            <Button
                              type="button"
                              size="icon"
                              variant="ghost"
                              className="h-7 w-7 text-muted-foreground hover:text-destructive"
                              onClick={() => {
                                const list = (
                                  cfg.input_fields as Record<string, unknown>[]
                                ).filter((_, i) => i !== idx);
                                patchConfig({ input_fields: list });
                              }}
                            >
                              <Trash2 className="h-3 w-3" />
                            </Button>
                          )}
                        </div>
                      </div>

                      <div className="grid grid-cols-2 gap-1.5 items-center">
                        <SelectField
                          disabled={!isAdmin}
                          value={String(field.type || "string")}
                          onValueChange={(t) => {
                            updateField({
                              type: t,
                              object_type_code:
                                t === "object_ref"
                                  ? field.object_type_code || objectTypes[0]?.code || ""
                                  : undefined,
                            });
                          }}
                          className="h-7 text-[11px]"
                          options={[
                            { value: "string", label: "文本 (string)" },
                            { value: "float", label: "小数 (float)" },
                            { value: "int", label: "整数 (int)" },
                            { value: "bool", label: "布尔 (bool)" },
                            { value: "object_ref", label: "本体实例选择器" },
                            { value: "json", label: "JSON 对象" },
                          ]}
                        />

                        {field.type === "object_ref" ? (
                          <SelectField
                            disabled={!isAdmin}
                            value={String(field.object_type_code || "")}
                            onValueChange={(v) => updateField({ object_type_code: v })}
                            className="h-7 text-[11px] font-mono"
                            options={objectTypes.map((ot) => ({
                              value: ot.code,
                              label: `${ot.name} (${ot.code})`,
                            }))}
                          />
                        ) : (
                          <Input
                            disabled={!isAdmin}
                            value={String(field.default ?? "")}
                            onChange={(e) => updateField({ default: e.target.value })}
                            placeholder="默认值（可选）"
                            className="h-7 text-[11px]"
                          />
                        )}
                      </div>

                      <div className="flex items-center justify-between gap-2 text-[11px]">
                        <Input
                          disabled={!isAdmin}
                          value={String(field.description || "")}
                          onChange={(e) => updateField({ description: e.target.value })}
                          placeholder="字段填写提示（可选）"
                          className="h-7 text-[11px] flex-1"
                        />
                        <label className="flex items-center gap-1 shrink-0 text-muted-foreground">
                          <Switch
                            disabled={!isAdmin}
                            checked={Boolean(field.required)}
                            onCheckedChange={(v) => updateField({ required: v })}
                          />
                          必填
                        </label>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}

            {/* LLM */}
            {selectedNode.type === "llm" && (
              <>
                <div className="space-y-1.5">
                  <Label>System Prompt</Label>
                  <Textarea
                    disabled={!isAdmin}
                    value={String(cfg.system_prompt || "")}
                    onChange={(e) => patchConfig({ system_prompt: e.target.value })}
                    className="min-h-[84px] text-xs"
                  />
                </div>
                <div className="space-y-1.5">
                  <Label>User Prompt（支持 {"{{input.xxx}}"} / {"{{vars.xxx}}"}）</Label>
                  <Textarea
                    disabled={!isAdmin}
                    value={String(cfg.user_prompt || "")}
                    onChange={(e) => patchConfig({ user_prompt: e.target.value })}
                    className="min-h-[84px] text-xs font-mono"
                  />
                </div>
                <div className="flex items-center justify-between rounded-lg border border-border bg-muted/20 p-2.5">
                  <div>
                    <div className="font-medium">自动注入租户本体元模型</div>
                    <div className="text-[10px] text-muted-foreground">
                      适合问题改写与结构化检索计划生成
                    </div>
                  </div>
                  <Switch
                    disabled={!isAdmin}
                    checked={Boolean(cfg.inject_ontology_schema)}
                    onCheckedChange={(v) => patchConfig({ inject_ontology_schema: v })}
                  />
                </div>
                <div className="grid grid-cols-2 gap-2.5">
                  <div className="space-y-1">
                    <Label>输出格式</Label>
                    <SelectField
                      disabled={!isAdmin}
                      value={String(cfg.output_format || "text")}
                      onValueChange={(v) => patchConfig({ output_format: v })}
                      className="h-8 text-xs"
                      options={[
                        { value: "text", label: "纯文本 (text)" },
                        { value: "json", label: "自动解析 JSON" },
                      ]}
                    />
                  </div>
                  <div className="space-y-1">
                    <Label>温度 (temperature)</Label>
                    <Input
                      disabled={!isAdmin}
                      type="number"
                      step="0.1"
                      min="0"
                      max="1.5"
                      value={String(cfg.temperature ?? 0.1)}
                      onChange={(e) =>
                        patchConfig({ temperature: parseFloat(e.target.value) || 0 })
                      }
                      className="h-8 text-xs"
                    />
                  </div>
                </div>
                <div className="space-y-1">
                  <Label>写入上下文变量名 (output_key)</Label>
                  <Input
                    disabled={!isAdmin}
                    value={String(cfg.output_key || "")}
                    onChange={(e) => patchConfig({ output_key: e.target.value })}
                    placeholder={selectedNode.id}
                    className="h-8 text-xs font-mono"
                  />
                </div>
              </>
            )}

            {/* AGENT */}
            {selectedNode.type === "agent" && (
              <>
                <div className="space-y-1.5">
                  <Label>任务提示词 (prompt)</Label>
                  <Textarea
                    disabled={!isAdmin}
                    value={String(cfg.prompt || cfg.user_prompt || "")}
                    onChange={(e) => patchConfig({ prompt: e.target.value })}
                    className="min-h-[84px] text-xs font-mono"
                  />
                </div>
                <div className="space-y-1.5">
                  <Label>附加系统指示 (system_prompt，可选)</Label>
                  <Textarea
                    disabled={!isAdmin}
                    value={String(cfg.system_prompt || "")}
                    onChange={(e) => patchConfig({ system_prompt: e.target.value })}
                    className="min-h-[60px] text-xs"
                  />
                </div>
                <div className="flex items-center justify-between rounded-lg border border-border bg-muted/20 p-2.5">
                  <span>允许自主调用写回 ActionType</span>
                  <Switch
                    disabled={!isAdmin}
                    checked={cfg.allow_actions !== false}
                    onCheckedChange={(v) => patchConfig({ allow_actions: v })}
                  />
                </div>
                {cfg.allow_actions !== false && actionTypes.length > 0 && (
                  <div className="space-y-1.5">
                    <Label>限定允许调用的 Action（留空表示全部）</Label>
                    <div className="flex flex-wrap gap-1.5">
                      {actionTypes.map((a) => {
                        const list = Array.isArray(cfg.allowed_action_codes)
                          ? (cfg.allowed_action_codes as string[])
                          : [];
                        const active = list.includes(a.code);
                        return (
                          <button
                            key={a.id}
                            type="button"
                            disabled={!isAdmin}
                            onClick={() => {
                              const next = active
                                ? list.filter((c) => c !== a.code)
                                : [...list, a.code];
                              patchConfig({
                                allowed_action_codes: next.length > 0 ? next : null,
                              });
                            }}
                            className={cn(
                              "rounded border px-2 py-0.5 text-[11px] font-mono transition-colors",
                              active
                                ? "border-primary bg-primary/15 text-primary"
                                : "border-border bg-card text-muted-foreground"
                            )}
                          >
                            {a.code}
                          </button>
                        );
                      })}
                    </div>
                  </div>
                )}
                <div className="grid grid-cols-2 gap-2.5">
                  <div className="space-y-1">
                    <Label>最大推理步数</Label>
                    <Input
                      disabled={!isAdmin}
                      type="number"
                      min="1"
                      max="20"
                      value={String(cfg.max_steps ?? 8)}
                      onChange={(e) =>
                        patchConfig({ max_steps: parseInt(e.target.value, 10) || 6 })
                      }
                      className="h-8 text-xs"
                    />
                  </div>
                  <div className="space-y-1">
                    <Label>output_key</Label>
                    <Input
                      disabled={!isAdmin}
                      value={String(cfg.output_key || "")}
                      onChange={(e) => patchConfig({ output_key: e.target.value })}
                      placeholder={selectedNode.id}
                      className="h-8 text-xs font-mono"
                    />
                  </div>
                </div>
              </>
            )}

            {/* ONTOLOGY_QUERY */}
            {selectedNode.type === "ontology_query" && (
              <>
                <div className="space-y-1.5">
                  <Label>引用上游检索计划变量 (query_plan_var，可选)</Label>
                  <Input
                    disabled={!isAdmin}
                    value={String(cfg.query_plan_var || "")}
                    onChange={(e) =>
                      patchConfig({ query_plan_var: e.target.value.trim() || undefined })
                    }
                    placeholder="如 vars.query_plan（与上游 JSON LLM 联动）"
                    className="h-8 text-xs font-mono"
                  />
                </div>
                <div className="space-y-1.5">
                  <Label>静态语义查询模板 (query_expr)</Label>
                  <Input
                    disabled={!isAdmin}
                    value={String(cfg.query_expr || "")}
                    onChange={(e) =>
                      patchConfig({ query_expr: e.target.value || undefined })
                    }
                    placeholder="如 {{input.question}}"
                    className="h-8 text-xs font-mono"
                  />
                </div>
                <div className="space-y-1.5">
                  <Label>限定对象类型 (object_type_codes)</Label>
                  <div className="flex flex-wrap gap-1.5">
                    {objectTypes.map((ot) => {
                      const list = Array.isArray(cfg.object_type_codes)
                        ? (cfg.object_type_codes as string[])
                        : [];
                      const active = list.includes(ot.code);
                      return (
                        <button
                          key={ot.id}
                          type="button"
                          disabled={!isAdmin}
                          onClick={() => {
                            const next = active
                              ? list.filter((c) => c !== ot.code)
                              : [...list, ot.code];
                            patchConfig({
                              object_type_codes: next.length > 0 ? next : undefined,
                            });
                          }}
                          className={cn(
                            "rounded border px-2 py-0.5 text-[11px] transition-colors",
                            active
                              ? "border-primary bg-primary/15 text-primary font-medium"
                              : "border-border bg-card text-muted-foreground"
                          )}
                        >
                          {ot.name} ({ot.code})
                        </button>
                      );
                    })}
                  </div>
                </div>
                <div className="grid grid-cols-3 gap-2">
                  <div className="space-y-1">
                    <Label>Top K</Label>
                    <Input
                      disabled={!isAdmin}
                      type="number"
                      min="1"
                      max="50"
                      value={String(cfg.top_k ?? 10)}
                      onChange={(e) =>
                        patchConfig({ top_k: parseInt(e.target.value, 10) || 10 })
                      }
                      className="h-8 text-xs"
                    />
                  </div>
                  <div className="space-y-1">
                    <Label>图展开跳数</Label>
                    <SelectField
                      disabled={!isAdmin}
                      value={String(cfg.expand_depth ?? 1)}
                      onValueChange={(v) => patchConfig({ expand_depth: parseInt(v, 10) })}
                      className="h-8 text-xs"
                      options={[
                        { value: "0", label: "0 跳" },
                        { value: "1", label: "1 跳" },
                        { value: "2", label: "2 跳" },
                        { value: "3", label: "3 跳" },
                      ]}
                    />
                  </div>
                  <div className="space-y-1">
                    <Label>output_key</Label>
                    <Input
                      disabled={!isAdmin}
                      value={String(cfg.output_key || "")}
                      onChange={(e) => patchConfig({ output_key: e.target.value })}
                      className="h-8 text-xs font-mono"
                    />
                  </div>
                </div>
              </>
            )}

            {/* ONTOLOGY_ACTION */}
            {selectedNode.type === "ontology_action" && (
              <>
                <div className="space-y-1.5">
                  <Label>选择本体动作 (action_code) *</Label>
                  <SelectField
                    disabled={!isAdmin}
                    value={String(cfg.action_code || "")}
                    onValueChange={(nextCode) => {
                      const found = actionTypes.find((a) => a.code === nextCode);
                      const nextParams: Record<string, unknown> = {};
                      (found?.input_schema || []).forEach((p) => {
                        nextParams[p.name] = `{{input.${p.name}}}`;
                      });
                      patchConfig({
                        action_code: nextCode,
                        require_approval: Boolean(found?.require_approval),
                        params: nextParams,
                      });
                    }}
                    className="h-8 text-xs"
                    placeholder="-- 请选择 ActionType --"
                    options={[
                      { value: "", label: "-- 请选择 ActionType --" },
                      ...actionTypes.map((a) => ({
                        value: a.code,
                        label: `${a.name} (${a.code})`,
                      })),
                    ]}
                  />
                </div>

                <div className="flex items-center justify-between rounded-lg border border-border bg-muted/20 p-2.5">
                  <div>
                    <div className="font-medium">执行前强制人工审批</div>
                    <div className="text-[10px] text-muted-foreground">
                      挂起并支持审批人改参后恢复执行
                    </div>
                  </div>
                  <Switch
                    disabled={!isAdmin}
                    checked={Boolean(cfg.require_approval)}
                    onCheckedChange={(v) => patchConfig({ require_approval: v })}
                  />
                </div>

                {selectedAction && (
                  <div className="space-y-2 rounded-lg border border-border bg-muted/15 p-3">
                    <div className="text-[11px] font-medium text-muted-foreground">
                      动作入参模板映射 (params)
                    </div>
                    {selectedAction.input_schema.map((p) => {
                      const paramsObj = (cfg.params as Record<string, unknown>) || {};
                      return (
                        <div key={p.name} className="space-y-1">
                          <div className="flex items-center justify-between">
                            <span className="font-mono text-[11px]">
                              {p.label} ({p.name}){p.required ? " *" : ""}
                            </span>
                            <Badge variant="secondary" className="text-[10px]">
                              {p.type}
                            </Badge>
                          </div>
                          <Input
                            disabled={!isAdmin}
                            value={String(paramsObj[p.name] ?? "")}
                            onChange={(e) =>
                              patchConfig({
                                params: { ...paramsObj, [p.name]: e.target.value },
                              })
                            }
                            placeholder={`如 {{input.${p.name}}}`}
                            className="h-8 text-xs font-mono"
                          />
                        </div>
                      );
                    })}
                  </div>
                )}

                <div className="space-y-1">
                  <Label>output_key</Label>
                  <Input
                    disabled={!isAdmin}
                    value={String(cfg.output_key || "")}
                    onChange={(e) => patchConfig({ output_key: e.target.value })}
                    className="h-8 text-xs font-mono"
                  />
                </div>
              </>
            )}

            {/* KNOWLEDGE_SEARCH */}
            {selectedNode.type === "knowledge_search" && (
              <>
                <div className="space-y-1.5">
                  <Label>检索问题模板 (query_expr) *</Label>
                  <Input
                    disabled={!isAdmin}
                    value={String(cfg.query_expr || "")}
                    onChange={(e) => patchConfig({ query_expr: e.target.value })}
                    placeholder="如 {{input.focus}} 或 {{input.question}}"
                    className="h-8 text-xs font-mono"
                  />
                </div>
                <div className="space-y-1.5">
                  <Label>本体作用域对象 UUID 模板 (object_ids_expr，可选)</Label>
                  <Input
                    disabled={!isAdmin}
                    value={String(cfg.object_ids_expr || "")}
                    onChange={(e) =>
                      patchConfig({
                        object_ids_expr: e.target.value.trim() || undefined,
                      })
                    }
                    placeholder="如 {{input.requirement_id}}（留空为租户全局）"
                    className="h-8 text-xs font-mono"
                  />
                </div>
                <div className="grid grid-cols-2 gap-2.5">
                  <div className="space-y-1">
                    <Label>召回模式 (search_mode)</Label>
                    <SelectField
                      disabled={!isAdmin}
                      className="h-8 text-xs"
                      value={String(cfg.search_mode || "hybrid")}
                      onValueChange={(v) => patchConfig({ search_mode: v })}
                      options={[
                        { value: "hybrid", label: "双路混合 (RRF)" },
                        { value: "vector", label: "纯语义向量" },
                        { value: "keyword", label: "纯关键词" },
                      ]}
                    />
                  </div>
                  <div className="space-y-1">
                    <Label>图谱穿透跳数 (0~3)</Label>
                    <SelectField
                      disabled={!isAdmin}
                      className="h-8 text-xs"
                      value={String(cfg.expand_depth ?? 1)}
                      onValueChange={(v) =>
                        patchConfig({ expand_depth: parseInt(v, 10) || 0 })
                      }
                      options={[
                        { value: "0", label: "0 跳（仅本对象）" },
                        { value: "1", label: "1 跳关联文档" },
                        { value: "2", label: "2 跳关联文档" },
                        { value: "3", label: "3 跳关联文档" },
                      ]}
                    />
                  </div>
                </div>
                <div className="grid grid-cols-2 gap-2.5">
                  <div className="space-y-1">
                    <Label>相邻上下文窗口</Label>
                    <SelectField
                      disabled={!isAdmin}
                      className="h-8 text-xs"
                      value={String(cfg.neighbor_window ?? 1)}
                      onValueChange={(v) =>
                        patchConfig({ neighbor_window: parseInt(v, 10) || 0 })
                      }
                      options={[
                        { value: "0", label: "不扩展 (0)" },
                        { value: "1", label: "前后各 1 块" },
                        { value: "2", label: "前后各 2 块" },
                      ]}
                    />
                  </div>
                  <div className="space-y-1">
                    <Label>Top-K</Label>
                    <Input
                      disabled={!isAdmin}
                      type="number"
                      min="1"
                      max="30"
                      value={String(cfg.top_k ?? 6)}
                      onChange={(e) =>
                        patchConfig({ top_k: parseInt(e.target.value, 10) || 6 })
                      }
                      className="h-8 text-xs font-mono"
                    />
                  </div>
                </div>
                <div className="space-y-2 rounded-lg border border-border bg-muted/20 p-2.5">
                  <div className="flex items-center justify-between">
                    <span>开启 DeepSeek 提问重写</span>
                    <Switch
                      disabled={!isAdmin}
                      checked={Boolean(cfg.rewrite_query)}
                      onCheckedChange={(v) => patchConfig({ rewrite_query: v })}
                    />
                  </div>
                  <div className="flex items-center justify-between">
                    <span>启用百炼 Rerank 精排</span>
                    <Switch
                      disabled={!isAdmin}
                      checked={Boolean(cfg.use_rerank)}
                      onCheckedChange={(v) => patchConfig({ use_rerank: v })}
                    />
                  </div>
                </div>
                <div className="space-y-1.5">
                  <Label>限定文档分类 (doc_types，留空表示全部)</Label>
                  <div className="flex flex-wrap gap-1.5">
                    {(Object.keys(DOC_TYPE_LABELS) as DocType[]).map((dt) => {
                      const list = Array.isArray(cfg.doc_types)
                        ? (cfg.doc_types as string[])
                        : [];
                      const active = list.includes(dt);
                      return (
                        <button
                          key={dt}
                          type="button"
                          disabled={!isAdmin}
                          onClick={() => {
                            const next = active
                              ? list.filter((x) => x !== dt)
                              : [...list, dt];
                            patchConfig({
                              doc_types: next.length > 0 ? next : null,
                            });
                          }}
                          className={cn(
                            "rounded border px-2 py-0.5 text-[11px] transition-colors",
                            active
                              ? "border-primary bg-primary/15 text-primary font-medium"
                              : "border-border bg-card text-muted-foreground"
                          )}
                        >
                          {DOC_TYPE_LABELS[dt]}
                        </button>
                      );
                    })}
                  </div>
                </div>
                <div className="space-y-1">
                  <Label>output_key</Label>
                  <Input
                    disabled={!isAdmin}
                    value={String(cfg.output_key || "")}
                    onChange={(e) => patchConfig({ output_key: e.target.value })}
                    placeholder={selectedNode.id}
                    className="h-8 text-xs font-mono"
                  />
                </div>
              </>
            )}

            {/* CONDITION */}
            {selectedNode.type === "condition" && (
              <>
                <div className="space-y-1.5">
                  <Label>判断变量路径 (variable)</Label>
                  <Input
                    disabled={!isAdmin}
                    value={String(cfg.variable || "")}
                    onChange={(e) => patchConfig({ variable: e.target.value })}
                    placeholder="如 input.price 或 vars.review.pass"
                    className="h-8 text-xs font-mono"
                  />
                </div>
                <div className="space-y-1.5">
                  <Label>未命中时的默认路由 (default_route)</Label>
                  <Input
                    disabled={!isAdmin}
                    value={String(cfg.default_route || "default")}
                    onChange={(e) => patchConfig({ default_route: e.target.value })}
                    className="h-8 text-xs font-mono"
                  />
                </div>
                <div className="space-y-2">
                  <div className="flex items-center justify-between">
                    <Label>分支判断规则 (cases)</Label>
                    {isAdmin && (
                      <Button
                        size="xs"
                        variant="outline"
                        onClick={() => {
                          const list = Array.isArray(cfg.cases)
                            ? [...(cfg.cases as Record<string, unknown>[])]
                            : [];
                          list.push({ op: "eq", value: "", route: `branch_${list.length + 1}` });
                          patchConfig({ cases: list });
                        }}
                      >
                        <Plus className="h-3 w-3" />
                        添加分支
                      </Button>
                    )}
                  </div>
                  {(Array.isArray(cfg.cases)
                    ? (cfg.cases as { op: string; value?: unknown; route: string }[])
                    : []
                  ).map((c, idx) => (
                    <div
                      key={idx}
                      className="rounded-lg border border-border bg-muted/20 p-2.5 space-y-2"
                    >
                      <div className="grid grid-cols-2 gap-1.5">
                        <SelectField
                          disabled={!isAdmin}
                          value={c.op || "eq"}
                          onValueChange={(v) => {
                            const list = [...(cfg.cases as Record<string, unknown>[])];
                            list[idx] = { ...list[idx], op: v };
                            patchConfig({ cases: list });
                          }}
                          className="h-7 text-[11px]"
                          options={COND_OPS}
                        />
                        <Input
                          disabled={!isAdmin}
                          value={String(c.value ?? "")}
                          onChange={(e) => {
                            const raw = e.target.value;
                            const parsed =
                              raw !== "" && !Number.isNaN(Number(raw)) ? Number(raw) : raw;
                            const list = [...(cfg.cases as Record<string, unknown>[])];
                            list[idx] = { ...list[idx], value: parsed };
                            patchConfig({ cases: list });
                          }}
                          placeholder="目标值"
                          className="h-7 text-[11px] font-mono"
                        />
                      </div>
                      <div className="flex items-center gap-1.5">
                        <Input
                          disabled={!isAdmin}
                          value={String(c.route || "")}
                          onChange={(e) => {
                            const list = [...(cfg.cases as Record<string, unknown>[])];
                            list[idx] = { ...list[idx], route: e.target.value };
                            patchConfig({ cases: list });
                          }}
                          placeholder="路由 Key（对应连线 condition_key）"
                          className="h-7 text-[11px] font-mono flex-1"
                        />
                        {isAdmin && (
                          <Button
                            size="icon"
                            variant="ghost"
                            className="h-7 w-7 text-muted-foreground hover:text-destructive"
                            onClick={() => {
                              const list = (cfg.cases as Record<string, unknown>[]).filter(
                                (_, i) => i !== idx
                              );
                              patchConfig({ cases: list });
                            }}
                          >
                            <Trash2 className="h-3 w-3" />
                          </Button>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              </>
            )}

            {/* HUMAN_APPROVAL */}
            {selectedNode.type === "human_approval" && (
              <>
                <div className="space-y-1.5">
                  <Label>审批标题 (title)</Label>
                  <Input
                    disabled={!isAdmin}
                    value={String(cfg.title || "")}
                    onChange={(e) => patchConfig({ title: e.target.value })}
                    className="h-8 text-xs"
                  />
                </div>
                <div className="space-y-1.5">
                  <Label>审批说明 (description)</Label>
                  <Textarea
                    disabled={!isAdmin}
                    value={String(cfg.description || "")}
                    onChange={(e) => patchConfig({ description: e.target.value })}
                    className="min-h-[68px] text-xs"
                  />
                </div>
                <div className="space-y-1.5">
                  <Label>展示给审批人的载荷模板 (payload_expr JSON)</Label>
                  <Textarea
                    disabled={!isAdmin}
                    defaultValue={JSON.stringify(cfg.payload_expr || {}, null, 2)}
                    onBlur={(e) => {
                      try {
                        patchConfig({ payload_expr: JSON.parse(e.target.value) });
                      } catch {
                        // ignore until valid json
                      }
                    }}
                    className="min-h-[90px] font-mono text-[11px]"
                  />
                </div>
                <p className="text-[11px] text-muted-foreground">
                  提示：从此节点拉出两条连线并分别设置{" "}
                  <code className="font-mono">condition_key</code> 为{" "}
                  <code className="font-mono">approved</code> 与{" "}
                  <code className="font-mono">rejected</code> 即可实现审批分流。
                </p>
              </>
            )}

            {/* HTTP */}
            {selectedNode.type === "http" && (
              <>
                <div className="grid grid-cols-3 gap-2">
                  <div className="space-y-1">
                    <Label>方法</Label>
                    <SelectField
                      disabled={!isAdmin}
                      value={String(cfg.method || "POST")}
                      onValueChange={(v) => patchConfig({ method: v })}
                      className="h-8 text-xs font-mono"
                      options={["GET", "POST", "PUT", "PATCH", "DELETE"].map((m) => ({
                        value: m,
                        label: m,
                      }))}
                    />
                  </div>
                  <div className="col-span-2 space-y-1">
                    <Label>URL *</Label>
                    <Input
                      disabled={!isAdmin}
                      value={String(cfg.url || "")}
                      onChange={(e) => patchConfig({ url: e.target.value })}
                      placeholder="https://..."
                      className="h-8 text-xs font-mono"
                    />
                  </div>
                </div>
                <div className="space-y-1.5">
                  <Label>请求体 body (JSON 模板)</Label>
                  <Textarea
                    disabled={!isAdmin}
                    defaultValue={JSON.stringify(cfg.body ?? {}, null, 2)}
                    onBlur={(e) => {
                      try {
                        patchConfig({ body: JSON.parse(e.target.value) });
                      } catch {
                        // keep previous
                      }
                    }}
                    className="min-h-[96px] font-mono text-[11px]"
                  />
                </div>
                <div className="space-y-1">
                  <Label>output_key</Label>
                  <Input
                    disabled={!isAdmin}
                    value={String(cfg.output_key || "")}
                    onChange={(e) => patchConfig({ output_key: e.target.value })}
                    className="h-8 text-xs font-mono"
                  />
                </div>
              </>
            )}

            {/* END */}
            {selectedNode.type === "end" && (
              <div className="space-y-1.5">
                <Label>最终输出映射 (output_mapping JSON，留空输出全部 vars)</Label>
                <Textarea
                  disabled={!isAdmin}
                  defaultValue={JSON.stringify(cfg.output_mapping || {}, null, 2)}
                  onBlur={(e) => {
                    try {
                      patchConfig({ output_mapping: JSON.parse(e.target.value) });
                    } catch {
                      // keep previous
                    }
                  }}
                  className="min-h-[120px] font-mono text-[11px]"
                />
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
