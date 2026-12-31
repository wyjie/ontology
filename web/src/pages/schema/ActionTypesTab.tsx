import {
  Edit3,
  Globe,
  Play,
  Plus,
  ShieldAlert,
  Trash2,
  Zap,
} from "lucide-react";
import { useCallback, useState } from "react";
import { ApiError } from "@/api/client";
import { ontologyApi } from "@/api/ontology";
import { DynamicPropertyForm } from "@/components/ontology/DynamicPropertyForm";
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
import { SelectField } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { confirm } from "@/stores/confirmStore";
import { toast } from "@/stores/toastStore";
import type {
  ActionOperation,
  ActionTypeOut,
  LinkTypeOut,
  ObjectTypeOut,
  PropertyDefinition,
  PropertyType,
} from "@/types/ontology";

const OP_LABELS: Record<ActionOperation["type"], string> = {
  create_object: "新建对象 (create_object)",
  update_object: "更新对象 (update_object)",
  create_link: "建立关系 (create_link)",
  replace_link: "替换关系 (replace_link)",
  delete_link: "删除关系 (delete_link)",
  batch_create_objects: "批量新建对象并挂边 (batch_create_objects)",
};

const PROP_TYPES: PropertyType[] = [
  "string",
  "int",
  "float",
  "bool",
  "date",
  "datetime",
  "enum",
  "array",
  "json",
];

interface ParamRow {
  name: string;
  label: string;
  type: PropertyType;
  required: boolean;
  enum_values?: string[] | null;
  ref_object_type_code: string;
  description: string;
}

const DEFAULT_OPS_JSON = JSON.stringify(
  [
    {
      type: "update_object",
      object_id_expr: "{{house_id}}",
      properties: {
        total_price: "{{new_price}}",
      },
    },
  ],
  null,
  2
);

interface ActionTypesTabProps {
  items: ActionTypeOut[];
  objectTypes: ObjectTypeOut[];
  linkTypes: LinkTypeOut[];
  isAdmin: boolean;
  onRefresh: () => Promise<void>;
}

export function ActionTypesTab({
  items,
  objectTypes,
  linkTypes,
  isAdmin,
  onRefresh,
}: ActionTypesTabProps) {
  const [modalOpen, setModalOpen] = useState(false);
  const [editing, setEditing] = useState<ActionTypeOut | null>(null);
  const [saving, setSaving] = useState(false);

  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [requireApproval, setRequireApproval] = useState(true);
  const [webhookUrl, setWebhookUrl] = useState("");
  const [targetObjectCodes, setTargetObjectCodes] = useState<string[]>([]);
  const [paramsList, setParamsList] = useState<ParamRow[]>([]);
  const [opsJson, setOpsJson] = useState(DEFAULT_OPS_JSON);
  const [opsMode, setOpsMode] = useState<"visual" | "json">("visual");
  const [opsList, setOpsList] = useState<ActionOperation[]>([]);

  // 试执行弹窗
  const [execTarget, setExecTarget] = useState<ActionTypeOut | null>(null);
  const [execValues, setExecValues] = useState<Record<string, unknown>>({});
  const [execErr, setExecErr] = useState<string | null>(null);
  const [executing, setExecuting] = useState(false);
  const [execResult, setExecResult] = useState<Record<string, unknown> | null>(null);

  const handleExecChange = useCallback(
    (vals: Record<string, unknown>, err: string | null) => {
      setExecValues(vals);
      setExecErr(err);
    },
    []
  );

  const syncOpsList = (next: ActionOperation[]) => {
    setOpsList(next);
    setOpsJson(JSON.stringify(next, null, 2));
  };

  const openCreate = () => {
    setEditing(null);
    setCode("");
    setName("");
    setDescription("");
    setRequireApproval(true);
    setWebhookUrl("");
    setTargetObjectCodes([]);
    setParamsList([
      {
        name: "house_id",
        label: "目标对象 ID",
        type: "string",
        required: true,
        ref_object_type_code: "",
        description: "",
      },
    ]);
    const initialOps: ActionOperation[] = JSON.parse(DEFAULT_OPS_JSON);
    setOpsList(initialOps);
    setOpsJson(DEFAULT_OPS_JSON);
    setOpsMode("visual");
    setModalOpen(true);
  };

  const openEdit = (act: ActionTypeOut) => {
    setEditing(act);
    setCode(act.code);
    setName(act.name);
    setDescription(act.description || "");
    setRequireApproval(act.require_approval);
    setWebhookUrl(act.outbound_webhook_url || "");
    setTargetObjectCodes(act.target_object_type_codes || []);
    setParamsList(
      act.input_schema.map((p) => ({
        name: p.name,
        label: p.label,
        type: p.type,
        required: p.required,
        enum_values: p.enum_values || null,
        ref_object_type_code: p.ref_object_type_code || "",
        description: p.description || "",
      }))
    );
    setOpsList(act.operations || []);
    setOpsJson(JSON.stringify(act.operations, null, 2));
    setOpsMode("visual");
    setModalOpen(true);
  };

  const openTestExecute = (act: ActionTypeOut) => {
    setExecTarget(act);
    setExecValues({});
    setExecErr(null);
    setExecResult(null);
  };

  const handleSave = async () => {
    if (!name.trim() || (!editing && !code.trim())) {
      toast.error("请填写动作编码与展示名称");
      return;
    }

    let operations: ActionOperation[];
    try {
      const parsed = JSON.parse(opsJson);
      if (!Array.isArray(parsed) || parsed.length === 0) {
        throw new Error("operations 必须是非空 JSON 数组");
      }
      operations = parsed;
    } catch (err) {
      toast.error("操作步骤 JSON 格式错误", err instanceof Error ? err.message : String(err));
      return;
    }

    const input_schema: PropertyDefinition[] = [];
    for (const r of paramsList) {
      if (!r.name.trim() || !r.label.trim()) {
        toast.error("入参定义不完整", "每个入参均需填写参数名和展示名");
        return;
      }
      input_schema.push({
        name: r.name.trim(),
        label: r.label.trim(),
        type: r.type,
        required: r.required,
        enum_values: r.type === "enum" ? r.enum_values || null : null,
        ref_object_type_code:
          r.type === "string" && r.ref_object_type_code.trim()
            ? r.ref_object_type_code.trim()
            : null,
        description: r.description.trim() || null,
      });
    }

    setSaving(true);
    try {
      if (editing) {
        await ontologyApi.updateActionType(editing.id, {
          name: name.trim(),
          description: description.trim() || null,
          input_schema,
          operations,
          require_approval: requireApproval,
          outbound_webhook_url: webhookUrl.trim() || null,
          target_object_type_codes: targetObjectCodes,
        });
        toast.success("动作类型已更新", name.trim());
      } else {
        await ontologyApi.createActionType({
          code: code.trim(),
          name: name.trim(),
          description: description.trim() || null,
          input_schema,
          operations,
          require_approval: requireApproval,
          outbound_webhook_url: webhookUrl.trim() || null,
          target_object_type_codes: targetObjectCodes,
        });
        toast.success("动作类型创建成功", name.trim());
      }
      setModalOpen(false);
      await onRefresh();
    } catch (err) {
      toast.error("保存失败", err instanceof ApiError ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async (act: ActionTypeOut) => {
    const ok = await confirm({
      title: `删除动作类型「${act.name}」`,
      description: `确认删除动作 ${act.code} 吗？删除后 Agent 将无法再调用该写回动作。`,
      confirmText: "确认删除",
      variant: "destructive",
    });
    if (!ok) return;
    try {
      await ontologyApi.deleteActionType(act.id);
      toast.success("已删除动作类型", act.name);
      await onRefresh();
    } catch (err) {
      toast.error("删除失败", err instanceof ApiError ? err.message : String(err));
    }
  };

  const handleExecute = async () => {
    if (!execTarget) return;
    if (execErr) {
      toast.error("参数校验未通过", execErr);
      return;
    }
    setExecuting(true);
    try {
      const res = await ontologyApi.executeAction(execTarget.code, execValues);
      setExecResult(res as unknown as Record<string, unknown>);
      toast.success("动作执行成功", `${res.action_name} 已完成事务提交`);
    } catch (err) {
      toast.error("动作执行失败", err instanceof ApiError ? err.message : String(err));
    } finally {
      setExecuting(false);
    }
  };

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-sm font-semibold">动作类型 (ActionType)</h2>
          <p className="text-xs text-muted-foreground mt-0.5">
            受控写回本体的声明式事务动作，自动暴露为 LangGraph Agent Tool（共 {items.length} 个）
          </p>
        </div>
        {isAdmin && (
          <Button size="sm" onClick={openCreate}>
            <Plus className="h-3.5 w-3.5" />
            新建动作类型
          </Button>
        )}
      </div>

      {items.length === 0 ? (
        <Card>
          <EmptyState
            icon={<Zap className="h-6 w-6" />}
            title="暂无动作类型"
            description="通过 ActionType 定义如「房源调价」「换绑经纪人」等受控业务写回操作。"
          />
        </Card>
      ) : (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          {items.map((act) => (
            <Card
              key={act.id}
              className="flex flex-col overflow-hidden hover:border-primary/40 hover:shadow-md transition-all"
            >
              <div className="p-4 flex-1 flex flex-col gap-3">
                <div className="min-w-0">
                  <div className="flex items-center gap-2 flex-wrap">
                    <Zap className="h-4 w-4 text-primary shrink-0" />
                    <h3 className="text-sm font-semibold">{act.name}</h3>
                    <Badge variant="outline" className="font-mono text-[10px]">
                      {act.code}
                    </Badge>
                    {act.require_approval ? (
                      <Badge variant="warning" className="gap-1">
                        <ShieldAlert className="h-2.5 w-2.5" />
                        需人工审批
                      </Badge>
                    ) : (
                      <Badge variant="success">自动执行</Badge>
                    )}
                    {(act.target_object_type_codes || []).map((tCode) => (
                      <Badge
                        key={tCode}
                        variant="secondary"
                        className="font-mono text-[10px]"
                        title="关联目标对象类型（用于 Agent search_actions 精准检索）"
                      >
                        @{tCode}
                      </Badge>
                    ))}
                  </div>
                  <p className="text-xs text-muted-foreground mt-1.5 leading-relaxed line-clamp-2 min-h-[20px]">
                    {act.description || "暂无动作说明"}
                  </p>
                </div>

                <div className="grid grid-cols-2 gap-2.5 text-xs flex-1">
                  <div className="rounded-lg border border-border/70 bg-muted/25 p-2.5">
                    <div className="text-[10px] font-medium text-muted-foreground mb-1.5">
                      入参定义 ({act.input_schema.length})
                    </div>
                    <div className="space-y-1">
                      {act.input_schema.map((p) => (
                        <div key={p.name} className="flex items-center justify-between gap-1">
                          <span className="font-mono text-[11px] truncate">
                            {p.name}
                            {p.required && <span className="text-rose-500">*</span>}
                          </span>
                          <span className="text-[10px] text-muted-foreground font-mono shrink-0">
                            {p.ref_object_type_code ? `→ ${p.ref_object_type_code}` : p.type}
                          </span>
                        </div>
                      ))}
                    </div>
                  </div>

                  <div className="rounded-lg border border-border/70 bg-muted/25 p-2.5">
                    <div className="text-[10px] font-medium text-muted-foreground mb-1.5">
                      声明式操作流水 ({act.operations.length} 步)
                    </div>
                    <div className="space-y-1">
                      {act.operations.map((op, i) => (
                        <div key={i} className="text-[11px] truncate">
                          <span className="font-mono text-muted-foreground mr-1">#{i}</span>
                          {OP_LABELS[op.type] || op.type}
                        </div>
                      ))}
                    </div>
                  </div>
                </div>
              </div>

              <div className="mt-auto flex items-center justify-between gap-2 px-4 py-2.5 border-t border-border bg-muted/25">
                <div className="min-w-0 flex-1">
                  {act.outbound_webhook_url ? (
                    <div className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
                      <Globe className="h-3 w-3 shrink-0" />
                      <span className="truncate font-mono">{act.outbound_webhook_url}</span>
                    </div>
                  ) : (
                    <span className="text-[11px] text-muted-foreground">
                      无出站回调配置
                    </span>
                  )}
                </div>

                <div className="flex items-center gap-1.5 shrink-0">
                  <Button
                    variant="outline"
                    size="xs"
                    onClick={() => openTestExecute(act)}
                    title="直接试执行动作"
                  >
                    <Play className="h-3 w-3" />
                    试执行
                  </Button>
                  {isAdmin && (
                    <>
                      <Button
                        variant="outline"
                        size="xs"
                        onClick={() => openEdit(act)}
                      >
                        <Edit3 className="h-3 w-3" />
                        编辑
                      </Button>
                      <Button
                        variant="ghost"
                        size="icon"
                        className="h-7 w-7 text-muted-foreground hover:text-destructive"
                        onClick={() => handleDelete(act)}
                        title="删除"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </Button>
                    </>
                  )}
                </div>
              </div>
            </Card>
          ))}
        </div>
      )}

      {/* 创建 / 编辑弹窗 */}
      <Dialog open={modalOpen} onOpenChange={setModalOpen}>
        <DialogContent size="sheet-wide">
          <DialogHeader>
            <DialogTitle>
              {editing ? `编辑动作类型：${editing.name}` : "新建动作类型 (ActionType)"}
            </DialogTitle>
            <DialogDescription>
              操作步骤值支持 <code className="font-mono">{"{{param}}"}</code> 与前序步骤输出{" "}
              <code className="font-mono">{"{{step_0.object_id}}"}</code> 占位符。
            </DialogDescription>
          </DialogHeader>
          <DialogBody className="space-y-5">
            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-1.5">
                <Label>动作编码 (code) *</Label>
                <Input
                  value={code}
                  disabled={Boolean(editing)}
                  onChange={(e) => setCode(e.target.value)}
                  placeholder="如 adjust_house_price"
                  className="font-mono"
                />
              </div>
              <div className="space-y-1.5">
                <Label>展示名称 *</Label>
                <Input
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="如 房源挂牌调价"
                />
              </div>
            </div>

            <div className="space-y-1.5">
              <Label>动作描述（作为 Agent Tool Description）</Label>
              <Textarea
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                placeholder="详细说明何时应调用此动作以及业务含义..."
              />
            </div>

            <div className="grid grid-cols-2 gap-3 rounded-lg border border-border bg-muted/20 p-3">
              <div className="flex items-center justify-between gap-2">
                <div>
                  <div className="text-xs font-medium">Agent 调用前需人工审批</div>
                  <div className="text-[11px] text-muted-foreground">
                    开启后触发 LangGraph interrupt 挂起等待人工确认/改参
                  </div>
                </div>
                <Switch
                  checked={requireApproval}
                  onCheckedChange={setRequireApproval}
                />
              </div>
              <div className="space-y-1">
                <Label>执行成功出站回调 URL（可选）</Label>
                <Input
                  value={webhookUrl}
                  onChange={(e) => setWebhookUrl(e.target.value)}
                  placeholder="https://erp.company.com/hooks/ontology"
                  className="h-8 text-xs font-mono"
                />
              </div>
            </div>

            {objectTypes.length > 0 && (
              <div className="space-y-1.5 rounded-lg border border-border bg-muted/15 p-3">
                <div className="flex items-center justify-between gap-2">
                  <Label>关联对象类型 (target_object_type_codes，用于 Agent 精准检索)</Label>
                  {targetObjectCodes.length > 0 && (
                    <button
                      type="button"
                      onClick={() => setTargetObjectCodes([])}
                      className="text-[11px] text-muted-foreground hover:text-primary"
                    >
                      清空以自动推导
                    </button>
                  )}
                </div>
                <p className="text-[11px] text-muted-foreground">
                  留空保存时系统会自动从操作流水（operations）和对象引用参数（ref_object_type_code / *_id）推导。
                </p>
                <div className="flex flex-wrap gap-1.5 pt-1">
                  {objectTypes.map((ot) => {
                    const selected = targetObjectCodes.includes(ot.code);
                    return (
                      <button
                        key={ot.id}
                        type="button"
                        onClick={() =>
                          setTargetObjectCodes((prev) =>
                            prev.includes(ot.code)
                              ? prev.filter((c) => c !== ot.code)
                              : [...prev, ot.code]
                          )
                        }
                        className={`rounded-md border px-2.5 py-1 text-[11px] font-mono transition-colors ${
                          selected
                            ? "border-primary bg-primary/15 text-primary font-medium"
                            : "border-border bg-card text-muted-foreground hover:border-primary/50"
                        }`}
                      >
                        {ot.name} ({ot.code})
                      </button>
                    );
                  })}
                </div>
              </div>
            )}

            {/* 入参 Schema */}
            <div className="space-y-2.5">
              <div className="flex items-center justify-between">
                <Label>入参定义 (input_schema)</Label>
                <Button
                  type="button"
                  variant="outline"
                  size="xs"
                  onClick={() =>
                    setParamsList((prev) => [
                      ...prev,
                      {
                        name: "",
                        label: "",
                        type: "string",
                        required: true,
                        ref_object_type_code: "",
                        description: "",
                      },
                    ])
                  }
                >
                  <Plus className="h-3 w-3" />
                  添加入参
                </Button>
              </div>
              {paramsList.map((row, idx) => (
                <div
                  key={idx}
                  className="rounded-lg border border-border bg-muted/15 p-2 space-y-2"
                >
                  <div className="grid grid-cols-12 gap-2 items-center">
                    <Input
                      className="col-span-3 h-8 text-xs font-mono"
                      placeholder="参数名"
                      value={row.name}
                      onChange={(e) =>
                        setParamsList((prev) =>
                          prev.map((r, i) => (i === idx ? { ...r, name: e.target.value } : r))
                        )
                      }
                    />
                    <Input
                      className="col-span-3 h-8 text-xs"
                      placeholder="展示名"
                      value={row.label}
                      onChange={(e) =>
                        setParamsList((prev) =>
                          prev.map((r, i) => (i === idx ? { ...r, label: e.target.value } : r))
                        )
                      }
                    />
                    <div className="col-span-2">
                      <SelectField
                        className="h-8 text-xs font-mono"
                        value={row.type}
                        onValueChange={(v) =>
                          setParamsList((prev) =>
                            prev.map((r, i) =>
                              i === idx
                                ? {
                                    ...r,
                                    type: v as PropertyType,
                                    ref_object_type_code: v === "string" ? r.ref_object_type_code : "",
                                  }
                                : r
                            )
                          )
                        }
                        options={PROP_TYPES.map((t) => ({ value: t, label: t }))}
                      />
                    </div>
                    <Input
                      className="col-span-2 h-8 text-xs"
                      placeholder="说明"
                      value={row.description}
                      onChange={(e) =>
                        setParamsList((prev) =>
                          prev.map((r, i) =>
                            i === idx ? { ...r, description: e.target.value } : r
                          )
                        )
                      }
                    />
                    <div className="col-span-1 flex justify-center">
                      <Switch
                        checked={row.required}
                        onCheckedChange={(v) =>
                          setParamsList((prev) =>
                            prev.map((r, i) => (i === idx ? { ...r, required: v } : r))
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
                          setParamsList((prev) => prev.filter((_, i) => i !== idx))
                        }
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </Button>
                    </div>
                  </div>
                  {row.type === "string" && objectTypes.length > 0 && (
                    <div className="flex items-center gap-2 pl-1">
                      <span className="text-[11px] text-muted-foreground shrink-0">
                        对象引用选择器（可选，审批与表单自动渲染下拉）：
                      </span>
                      <div className="w-56">
                        <SelectField
                          className="h-7 text-[11px] font-mono"
                          value={row.ref_object_type_code || "__none__"}
                          onValueChange={(v) =>
                            setParamsList((prev) =>
                              prev.map((r, i) =>
                                i === idx
                                  ? { ...r, ref_object_type_code: v === "__none__" ? "" : v }
                                  : r
                              )
                            )
                          }
                          options={[
                            { value: "__none__", label: "普通字符串（不关联对象）" },
                            ...objectTypes.map((ot) => ({
                              value: ot.code,
                              label: `引用 ${ot.name} (${ot.code})`,
                            })),
                          ]}
                        />
                      </div>
                    </div>
                  )}
                </div>
              ))}
            </div>

            {/* 声明式操作流水线（支持可视化编辑 batch_create_objects 等全部 6 类操作与 JSON 双模切换） */}
            <div className="space-y-2.5">
              <div className="flex items-center justify-between gap-2 flex-wrap">
                <Label>声明式操作流水线 (operations) *</Label>
                <div className="flex items-center gap-1.5">
                  {opsMode === "visual" && (
                    <Button
                      type="button"
                      variant="outline"
                      size="xs"
                      onClick={() =>
                        syncOpsList([
                          ...opsList,
                          {
                            type: "batch_create_objects",
                            object_type_code: objectTypes[0]?.code || "test_case",
                            items_expr: "{{items}}",
                            default_properties: {},
                            link_type_code: linkTypes[0]?.code || null,
                            link_direction: "in",
                            parent_object_id_expr: "{{parent_id}}",
                          },
                        ])
                      }
                    >
                      <Plus className="h-3 w-3" />
                      添加操作步骤
                    </Button>
                  )}
                  <Button
                    type="button"
                    variant="ghost"
                    size="xs"
                    onClick={() => {
                      if (opsMode === "json") {
                        try {
                          const parsed = JSON.parse(opsJson);
                          if (Array.isArray(parsed)) setOpsList(parsed);
                          setOpsMode("visual");
                        } catch {
                          toast.error("请先修复 JSON 格式后再切回可视化模式");
                        }
                      } else {
                        setOpsJson(JSON.stringify(opsList, null, 2));
                        setOpsMode("json");
                      }
                    }}
                  >
                    {opsMode === "visual" ? "切换 JSON 模式" : "切换可视化模式"}
                  </Button>
                </div>
              </div>

              {opsMode === "json" ? (
                <Textarea
                  value={opsJson}
                  onChange={(e) => setOpsJson(e.target.value)}
                  className="min-h-[220px] font-mono text-xs leading-relaxed"
                />
              ) : (
                <div className="space-y-2.5">
                  {opsList.map((op, idx) => (
                    <div
                      key={idx}
                      className="rounded-xl border border-border bg-muted/15 p-3 space-y-2.5 text-xs"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-2 flex-1">
                          <Badge variant="outline" className="font-mono text-[10px]">
                            step_{idx}
                          </Badge>
                          <div className="w-72">
                            <SelectField
                              className="h-8 text-xs"
                              value={op.type}
                              onValueChange={(newType) => {
                                const t = newType as ActionOperation["type"];
                                let replacement: ActionOperation;
                                if (t === "batch_create_objects") {
                                  replacement = {
                                    type: "batch_create_objects",
                                    object_type_code: objectTypes[0]?.code || "test_case",
                                    items_expr: "{{test_cases}}",
                                    default_properties: {},
                                    link_type_code: null,
                                    link_direction: "in",
                                    parent_object_id_expr: null,
                                  };
                                } else if (t === "create_object") {
                                  replacement = {
                                    type: "create_object",
                                    object_type_code: objectTypes[0]?.code || "",
                                    properties: {},
                                  };
                                } else if (t === "update_object") {
                                  replacement = {
                                    type: "update_object",
                                    object_id_expr: "{{object_id}}",
                                    properties: {},
                                  };
                                } else if (t === "create_link") {
                                  replacement = {
                                    type: "create_link",
                                    link_type_code: linkTypes[0]?.code || "",
                                    source_id_expr: "{{source_id}}",
                                    target_id_expr: "{{step_0.object_id}}",
                                  };
                                } else if (t === "replace_link") {
                                  replacement = {
                                    type: "replace_link",
                                    link_type_code: linkTypes[0]?.code || "",
                                    direction: "out",
                                    object_id_expr: "{{object_id}}",
                                    peer_id_expr: "{{peer_id}}",
                                  };
                                } else {
                                  replacement = {
                                    type: "delete_link",
                                    link_type_code: linkTypes[0]?.code || "",
                                    source_id_expr: "{{source_id}}",
                                    target_id_expr: "{{target_id}}",
                                  };
                                }
                                syncOpsList(
                                  opsList.map((item, i) => (i === idx ? replacement : item))
                                );
                              }}
                              options={(
                                Object.keys(OP_LABELS) as ActionOperation["type"][]
                              ).map((k) => ({ value: k, label: OP_LABELS[k] }))}
                            />
                          </div>
                        </div>
                        <Button
                          type="button"
                          variant="ghost"
                          size="icon"
                          className="h-7 w-7 text-muted-foreground hover:text-destructive"
                          disabled={opsList.length <= 1}
                          onClick={() =>
                            syncOpsList(opsList.filter((_, i) => i !== idx))
                          }
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </Button>
                      </div>

                      {op.type === "batch_create_objects" ? (
                        <div className="space-y-2.5 pt-1">
                          <div className="grid grid-cols-2 gap-2">
                            <div className="space-y-1">
                              <Label className="text-[11px]">目标对象类型 (object_type_code)</Label>
                              <SelectField
                                className="h-8 text-xs font-mono"
                                value={op.object_type_code}
                                onValueChange={(v) =>
                                  syncOpsList(
                                    opsList.map((item, i) =>
                                      i === idx && item.type === "batch_create_objects"
                                        ? { ...item, object_type_code: v }
                                        : item
                                    )
                                  )
                                }
                                options={objectTypes.map((ot) => ({
                                  value: ot.code,
                                  label: `${ot.name} (${ot.code})`,
                                }))}
                              />
                            </div>
                            <div className="space-y-1">
                              <Label className="text-[11px]">对象数组入参模板 (items_expr)</Label>
                              <Input
                                className="h-8 text-xs font-mono"
                                value={op.items_expr}
                                placeholder="{{test_cases}}"
                                onChange={(e) =>
                                  syncOpsList(
                                    opsList.map((item, i) =>
                                      i === idx && item.type === "batch_create_objects"
                                        ? { ...item, items_expr: e.target.value }
                                        : item
                                    )
                                  )
                                }
                              />
                            </div>
                          </div>

                          <div className="grid grid-cols-12 gap-2">
                            <div className="col-span-5 space-y-1">
                              <Label className="text-[11px]">自动建边关系类型（可选）</Label>
                              <SelectField
                                className="h-8 text-xs font-mono"
                                value={op.link_type_code || "__none__"}
                                onValueChange={(v) =>
                                  syncOpsList(
                                    opsList.map((item, i) =>
                                      i === idx && item.type === "batch_create_objects"
                                        ? {
                                            ...item,
                                            link_type_code: v === "__none__" ? null : v,
                                          }
                                        : item
                                    )
                                  )
                                }
                                options={[
                                  { value: "__none__", label: "不自动建边" },
                                  ...linkTypes.map((lt) => ({
                                    value: lt.code,
                                    label: `${lt.name} (${lt.code})`,
                                  })),
                                ]}
                              />
                            </div>
                            <div className="col-span-3 space-y-1">
                              <Label className="text-[11px]">方向</Label>
                              <SelectField
                                className="h-8 text-xs"
                                disabled={!op.link_type_code}
                                value={op.link_direction || "in"}
                                onValueChange={(v) =>
                                  syncOpsList(
                                    opsList.map((item, i) =>
                                      i === idx && item.type === "batch_create_objects"
                                        ? { ...item, link_direction: v as "in" | "out" }
                                        : item
                                    )
                                  )
                                }
                                options={[
                                  { value: "in", label: "父 → 新对象 (in)" },
                                  { value: "out", label: "新对象 → 父 (out)" },
                                ]}
                              />
                            </div>
                            <div className="col-span-4 space-y-1">
                              <Label className="text-[11px]">父对象 UUID 模板</Label>
                              <Input
                                className="h-8 text-xs font-mono"
                                disabled={!op.link_type_code}
                                value={op.parent_object_id_expr || ""}
                                placeholder="{{requirement_id}}"
                                onChange={(e) =>
                                  syncOpsList(
                                    opsList.map((item, i) =>
                                      i === idx && item.type === "batch_create_objects"
                                        ? {
                                            ...item,
                                            parent_object_id_expr: e.target.value || null,
                                          }
                                        : item
                                    )
                                  )
                                }
                              />
                            </div>
                          </div>
                        </div>
                      ) : (
                        <div className="rounded-lg bg-background/70 border border-border/60 p-2 font-mono text-[11px] text-muted-foreground overflow-x-auto">
                          {JSON.stringify(op)}
                          <div className="mt-1 text-[10px] font-sans text-muted-foreground/80">
                            提示：复杂属性映射可点右上角「切换 JSON 模式」精细编辑。
                          </div>
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>
          </DialogBody>
          <DialogFooter>
            <Button variant="outline" size="sm" onClick={() => setModalOpen(false)}>
              取消
            </Button>
            <Button size="sm" onClick={handleSave} disabled={saving}>
              {saving ? "保存中..." : "保存动作"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* 试执行弹窗 */}
      <Dialog open={Boolean(execTarget)} onOpenChange={(o) => !o && setExecTarget(null)}>
        <DialogContent size="md">
          <DialogHeader>
            <DialogTitle>试执行动作：{execTarget?.name}</DialogTitle>
            <DialogDescription>
              直接调用 <code className="font-mono">POST /api/ontology/actions/{execTarget?.code}/execute</code> 写回本体并记录审计事件。
            </DialogDescription>
          </DialogHeader>
          <DialogBody className="space-y-4">
            {execTarget && (
              <DynamicPropertyForm
                schema={execTarget.input_schema}
                onChange={handleExecChange}
              />
            )}
            {execResult && (
              <div className="space-y-1.5">
                <Label>执行返回结果</Label>
                <pre className="rounded-lg border border-emerald-500/30 bg-emerald-500/5 p-3 font-mono text-[11px] overflow-x-auto max-h-48">
                  {JSON.stringify(execResult, null, 2)}
                </pre>
              </div>
            )}
          </DialogBody>
          <DialogFooter>
            <Button variant="outline" size="sm" onClick={() => setExecTarget(null)}>
              关闭
            </Button>
            <Button size="sm" onClick={handleExecute} disabled={executing}>
              <Play className="h-3.5 w-3.5" />
              {executing ? "执行中..." : "立即执行"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
