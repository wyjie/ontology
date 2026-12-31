import { Boxes, Edit3, Plus, Sparkles, Trash2, Workflow } from "lucide-react";
import { useEffect, useState } from "react";
import { ApiError } from "@/api/client";
import { ontologyApi } from "@/api/ontology";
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
import { cn, getTypeColor } from "@/lib/utils";
import { confirm } from "@/stores/confirmStore";
import { toast } from "@/stores/toastStore";
import type {
  ObjectTypeOut,
  PropertyDefinition,
  PropertyType,
  StateMode,
} from "@/types/ontology";

const PROPERTY_TYPES: PropertyType[] = [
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

interface PropDraft {
  name: string;
  label: string;
  type: PropertyType;
  required: boolean;
  enumText: string;
  defaultVal: string;
  description: string;
}

function toPropDraft(p: PropertyDefinition): PropDraft {
  return {
    name: p.name,
    label: p.label,
    type: p.type,
    required: p.required,
    enumText: (p.enum_values || []).join(", "),
    defaultVal: p.default !== undefined && p.default !== null ? String(p.default) : "",
    description: p.description || "",
  };
}

interface ObjectTypesTabProps {
  items: ObjectTypeOut[];
  isAdmin: boolean;
  onRefresh: () => Promise<void>;
  externalEditTarget?: ObjectTypeOut | null;
  onClearExternalEdit?: () => void;
}

export function ObjectTypesTab({
  items,
  isAdmin,
  onRefresh,
  externalEditTarget,
  onClearExternalEdit,
}: ObjectTypesTabProps) {
  const [modalOpen, setModalOpen] = useState(false);
  const [editing, setEditing] = useState<ObjectTypeOut | null>(null);
  const [saving, setSaving] = useState(false);

  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [titleField, setTitleField] = useState("");
  const [propsList, setPropsList] = useState<PropDraft[]>([]);
  const [embEnabled, setEmbEnabled] = useState(false);
  const [embFields, setEmbFields] = useState<string[]>([]);
  const [stateEnabled, setStateEnabled] = useState(false);
  const [stateField, setStateField] = useState("status");
  const [stateInitial, setStateInitial] = useState("");
  const [stateMode, setStateMode] = useState<StateMode>("strict");
  const [transitionsText, setTransitionsText] = useState<Record<string, string>>({});

  const openCreate = () => {
    setEditing(null);
    setCode("");
    setName("");
    setDescription("");
    setTitleField("name");
    setPropsList([
      {
        name: "name",
        label: "名称",
        type: "string",
        required: true,
        enumText: "",
        defaultVal: "",
        description: "",
      },
    ]);
    setEmbEnabled(false);
    setEmbFields([]);
    setStateEnabled(false);
    setStateField("status");
    setStateInitial("");
    setStateMode("strict");
    setTransitionsText({});
    setModalOpen(true);
  };

  const openEdit = (ot: ObjectTypeOut) => {
    setEditing(ot);
    setCode(ot.code);
    setName(ot.name);
    setDescription(ot.description || "");
    setTitleField(ot.title_field || "");
    setPropsList(ot.properties_schema.map(toPropDraft));
    setEmbEnabled(Boolean(ot.embedding_config?.enabled));
    setEmbFields(ot.embedding_config?.fields || []);
    if (ot.state_config) {
      setStateEnabled(true);
      setStateField(ot.state_config.field);
      setStateInitial(ot.state_config.initial);
      setStateMode(ot.state_config.mode);
      const map: Record<string, string> = {};
      for (const [k, v] of Object.entries(ot.state_config.transitions || {})) {
        map[k] = v.join(", ");
      }
      setTransitionsText(map);
    } else {
      setStateEnabled(false);
      setStateField("status");
      setStateInitial("");
      setStateMode("strict");
      setTransitionsText({});
    }
    setModalOpen(true);
  };

  useEffect(() => {
    if (externalEditTarget) {
      openEdit(externalEditTarget);
      onClearExternalEdit?.();
    }
  }, [externalEditTarget, onClearExternalEdit]);

  const addPropRow = () => {
    setPropsList((prev) => [
      ...prev,
      {
        name: "",
        label: "",
        type: "string",
        required: false,
        enumText: "",
        defaultVal: "",
        description: "",
      },
    ]);
  };

  const updateProp = (idx: number, patch: Partial<PropDraft>) => {
    setPropsList((prev) =>
      prev.map((row, i) => (i === idx ? { ...row, ...patch } : row))
    );
  };

  const removeProp = (idx: number) => {
    setPropsList((prev) => prev.filter((_, i) => i !== idx));
  };

  const enumProps = propsList.filter((p) => p.type === "enum" && p.name.trim());
  const selectedStateProp = enumProps.find((p) => p.name === stateField);
  const selectedEnumValues = selectedStateProp
    ? selectedStateProp.enumText
        .split(/[,，]/)
        .map((s) => s.trim())
        .filter(Boolean)
    : [];

  const handleSave = async () => {
    if (!name.trim() || (!editing && !code.trim())) {
      toast.error("请完善基本信息", "对象编码和展示名称为必填项");
      return;
    }

    const properties_schema: PropertyDefinition[] = [];
    for (const row of propsList) {
      if (!row.name.trim() || !row.label.trim()) {
        toast.error("属性配置不完整", "每个属性必须填写字段名与展示名");
        return;
      }
      const def: PropertyDefinition = {
        name: row.name.trim(),
        label: row.label.trim(),
        type: row.type,
        required: row.required,
        description: row.description.trim() || null,
      };
      if (row.type === "enum") {
        const vals = row.enumText
          .split(/[,，]/)
          .map((s) => s.trim())
          .filter(Boolean);
        if (vals.length === 0) {
          toast.error("枚举值不能为空", `属性 ${row.name} 为 enum 类型，请填写枚举值`);
          return;
        }
        def.enum_values = vals;
      }
      if (row.defaultVal.trim()) {
        if (row.type === "int") def.default = parseInt(row.defaultVal, 10);
        else if (row.type === "float") def.default = parseFloat(row.defaultVal);
        else if (row.type === "bool") def.default = row.defaultVal === "true";
        else def.default = row.defaultVal.trim();
      }
      properties_schema.push(def);
    }

    const validFieldNames = new Set(properties_schema.map((p) => p.name));
    const embedding_config = embEnabled
      ? {
          enabled: true,
          fields: embFields.filter((f) => validFieldNames.has(f)),
        }
      : { enabled: false, fields: [] };

    if (embedding_config.enabled && embedding_config.fields.length === 0) {
      toast.error("向量配置不完整", "启用向量化时请至少勾选一个参与向量化的属性字段");
      return;
    }

    let state_config = null;
    if (stateEnabled) {
      const transitions: Record<string, string[]> = {};
      for (const st of selectedEnumValues) {
        const raw = transitionsText[st] || "";
        transitions[st] = raw
          .split(/[,，]/)
          .map((s) => s.trim())
          .filter(Boolean);
      }
      state_config = {
        field: stateField,
        initial: stateInitial || selectedEnumValues[0] || "",
        mode: stateMode,
        transitions,
      };
    }

    setSaving(true);
    try {
      if (editing) {
        await ontologyApi.updateObjectType(editing.id, {
          name: name.trim(),
          description: description.trim() || null,
          title_field: titleField && validFieldNames.has(titleField) ? titleField : null,
          properties_schema,
          embedding_config,
          state_config,
        });
        toast.success("对象类型已更新", `${name.trim()} (${editing.code})`);
      } else {
        await ontologyApi.createObjectType({
          code: code.trim(),
          name: name.trim(),
          description: description.trim() || null,
          title_field: titleField && validFieldNames.has(titleField) ? titleField : null,
          properties_schema,
          embedding_config,
          state_config,
        });
        toast.success("对象类型创建成功", `${name.trim()} (${code.trim()})`);
      }
      setModalOpen(false);
      await onRefresh();
    } catch (err) {
      toast.error("保存失败", err instanceof ApiError ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async (ot: ObjectTypeOut) => {
    const ok = await confirm({
      title: `删除对象类型「${ot.name}」`,
      description: `确认删除对象类型 ${ot.code} 吗？若该类型下仍有对象实例，后端将安全拦截删除操作。`,
      confirmText: "确认删除",
      variant: "destructive",
    });
    if (!ok) return;
    try {
      await ontologyApi.deleteObjectType(ot.id);
      toast.success("已删除对象类型", ot.name);
      await onRefresh();
    } catch (err) {
      toast.error("删除失败", err instanceof ApiError ? err.message : String(err));
    }
  };

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-sm font-semibold">对象类型 (ObjectType)</h2>
          <p className="text-xs text-muted-foreground mt-0.5">
            定义企业核心业务实体结构、状态生命周期与语义向量化字段（共 {items.length} 个）
          </p>
        </div>
        {isAdmin && (
          <Button size="sm" onClick={openCreate}>
            <Plus className="h-3.5 w-3.5" />
            新建对象类型
          </Button>
        )}
      </div>

      {items.length === 0 ? (
        <Card>
          <EmptyState
            icon={<Boxes className="h-6 w-6" />}
            title="暂无对象类型"
            description="点击右上角「新建对象类型」开始构建你的领域本体元模型。"
          />
        </Card>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
          {items.map((ot) => {
            const color = getTypeColor(ot.code);
            return (
              <Card
                key={ot.id}
                className="flex flex-col overflow-hidden hover:border-primary/40 transition-colors"
              >
                <div className="flex items-start justify-between gap-2 p-4 pb-3 border-b border-border/60">
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <span className={cn("h-2.5 w-2.5 rounded-full shrink-0", color.dot)} />
                      <h3 className="text-sm font-semibold truncate">{ot.name}</h3>
                      <Badge variant="outline" className="font-mono text-[10px]">
                        {ot.code}
                      </Badge>
                    </div>
                    <p className="text-xs text-muted-foreground mt-1 line-clamp-2">
                      {ot.description || "暂无描述"}
                    </p>
                  </div>
                  {isAdmin && (
                    <div className="flex items-center gap-1 shrink-0">
                      <Button
                        variant="ghost"
                        size="icon"
                        className="h-7 w-7"
                        onClick={() => openEdit(ot)}
                        title="编辑"
                      >
                        <Edit3 className="h-3.5 w-3.5" />
                      </Button>
                      <Button
                        variant="ghost"
                        size="icon"
                        className="h-7 w-7 text-muted-foreground hover:text-destructive"
                        onClick={() => handleDelete(ot)}
                        title="删除"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </Button>
                    </div>
                  )}
                </div>

                <div className="flex flex-wrap gap-1.5 px-4 pt-3">
                  <Badge variant="secondary">{ot.properties_schema.length} 个属性</Badge>
                  {ot.title_field && (
                    <Badge variant="outline" className="font-mono text-[10px]">
                      title: {ot.title_field}
                    </Badge>
                  )}
                  {ot.embedding_config?.enabled && (
                    <Badge variant="default" className="gap-1">
                      <Sparkles className="h-2.5 w-2.5" />
                      向量索引 ({ot.embedding_config.fields.length})
                    </Badge>
                  )}
                  {ot.state_config && (
                    <Badge variant="info" className="gap-1">
                      <Workflow className="h-2.5 w-2.5" />
                      状态机 ({ot.state_config.mode})
                    </Badge>
                  )}
                </div>

                <div className="p-4 pt-3 flex-1 flex flex-col">
                  <div className="flex-1 rounded-lg border border-border/70 bg-muted/25 divide-y divide-border/50 text-xs">
                    {ot.properties_schema.slice(0, 5).map((p) => (
                      <div
                        key={p.name}
                        className="flex items-center justify-between px-2.5 py-1.5 gap-2"
                      >
                        <div className="truncate">
                          <span className="font-medium">{p.label}</span>
                          <span className="ml-1.5 font-mono text-[10px] text-muted-foreground">
                            {p.name}
                          </span>
                          {p.required && <span className="text-rose-500 ml-0.5">*</span>}
                        </div>
                        <span className="font-mono text-[10px] text-muted-foreground shrink-0">
                          {p.type}
                        </span>
                      </div>
                    ))}
                    {ot.properties_schema.length > 5 && (
                      <div className="px-2.5 py-1.5 text-[11px] text-muted-foreground text-center">
                        共 {ot.properties_schema.length} 个属性，点击编辑查看全部
                      </div>
                    )}
                  </div>
                </div>
              </Card>
            );
          })}
        </div>
      )}

      <Dialog open={modalOpen} onOpenChange={setModalOpen}>
        <DialogContent size="sheet-wide">
          <DialogHeader>
            <DialogTitle>
              {editing ? `编辑对象类型：${editing.name}` : "新建对象类型 (ObjectType)"}
            </DialogTitle>
            <DialogDescription>
              所有配置均同步作为后端严格写入校验与 DeepSeek Agent 元模型理解依据。
            </DialogDescription>
          </DialogHeader>

          <DialogBody className="space-y-6">
            <section className="space-y-3">
              <h4 className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
                1. 基础定义
              </h4>
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                <div className="space-y-1.5">
                  <Label>对象编码 (code) *</Label>
                  <Input
                    value={code}
                    disabled={Boolean(editing)}
                    onChange={(e) => setCode(e.target.value)}
                    placeholder="小写蛇形，如 house"
                    className="font-mono"
                  />
                </div>
                <div className="space-y-1.5">
                  <Label>展示名称 (name) *</Label>
                  <Input
                    value={name}
                    onChange={(e) => setName(e.target.value)}
                    placeholder="例如：房产"
                  />
                </div>
                <div className="space-y-1.5">
                  <Label>标题映射字段 (title_field)</Label>
                  <SelectField
                    value={titleField}
                    onValueChange={setTitleField}
                    options={[
                      { value: "", label: "自动回退" },
                      ...propsList
                        .filter((p) => p.name.trim())
                        .map((p) => ({
                          value: p.name,
                          label: `${p.label || p.name} (${p.name})`,
                        })),
                    ]}
                  />
                </div>
              </div>
              <div className="space-y-1.5">
                <Label>业务说明 (同时提供给 AI Agent 理解)</Label>
                <Textarea
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                  placeholder="说明该实体代表的业务含义..."
                  className="min-h-[60px]"
                />
              </div>
            </section>

            <section className="space-y-3">
              <div className="flex items-center justify-between">
                <h4 className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
                  2. 属性字段定义 (properties_schema)
                </h4>
                <Button type="button" variant="outline" size="xs" onClick={addPropRow}>
                  <Plus className="h-3 w-3" />
                  添加字段
                </Button>
              </div>
              <div className="space-y-2.5">
                {propsList.map((row, idx) => (
                  <div
                    key={idx}
                    className="rounded-lg border border-border bg-muted/20 p-3 space-y-2.5"
                  >
                    <div className="grid grid-cols-12 gap-2 items-center">
                      <div className="col-span-3">
                        <Input
                          value={row.name}
                          onChange={(e) => updateProp(idx, { name: e.target.value })}
                          placeholder="字段名 (total_price)"
                          className="h-8 text-xs font-mono"
                        />
                      </div>
                      <div className="col-span-3">
                        <Input
                          value={row.label}
                          onChange={(e) => updateProp(idx, { label: e.target.value })}
                          placeholder="展示名 (挂牌总价)"
                          className="h-8 text-xs"
                        />
                      </div>
                      <div className="col-span-3">
                        <SelectField
                          value={row.type}
                          onValueChange={(v) =>
                            updateProp(idx, { type: v as PropertyType })
                          }
                          className="h-8 text-xs font-mono"
                          options={PROPERTY_TYPES.map((t) => ({ value: t, label: t }))}
                        />
                      </div>
                      <div className="col-span-2 flex items-center gap-1.5 justify-center">
                        <Switch
                          checked={row.required}
                          onCheckedChange={(v) => updateProp(idx, { required: v })}
                        />
                        <span className="text-[11px] text-muted-foreground">必填</span>
                      </div>
                      <div className="col-span-1 flex justify-end">
                        <Button
                          type="button"
                          variant="ghost"
                          size="icon"
                          className="h-7 w-7 text-muted-foreground hover:text-destructive"
                          onClick={() => removeProp(idx)}
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </Button>
                      </div>
                    </div>

                    <div className="grid grid-cols-12 gap-2">
                      {row.type === "enum" && (
                        <div className="col-span-6">
                          <Input
                            value={row.enumText}
                            onChange={(e) => updateProp(idx, { enumText: e.target.value })}
                            placeholder="枚举值，逗号分隔：listed, reserved, sold"
                            className="h-8 text-xs font-mono"
                          />
                        </div>
                      )}
                      <div className={row.type === "enum" ? "col-span-3" : "col-span-4"}>
                        <Input
                          value={row.defaultVal}
                          onChange={(e) => updateProp(idx, { defaultVal: e.target.value })}
                          placeholder="默认值（可选）"
                          className="h-8 text-xs"
                        />
                      </div>
                      <div className={row.type === "enum" ? "col-span-3" : "col-span-8"}>
                        <Input
                          value={row.description}
                          onChange={(e) => updateProp(idx, { description: e.target.value })}
                          placeholder="业务说明（辅助 Agent 理解字段口径）"
                          className="h-8 text-xs"
                        />
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            </section>

            <section className="space-y-3 rounded-xl border border-border p-4 bg-muted/15">
              <div className="flex items-center justify-between">
                <div>
                  <h4 className="text-xs font-semibold">3. 异步语义向量化 (embedding_config)</h4>
                  <p className="text-[11px] text-muted-foreground mt-0.5">
                    开启后，写入/更新实例时自动异步生成 pgvector 向量用于自然语言检索
                  </p>
                </div>
                <Switch checked={embEnabled} onCheckedChange={setEmbEnabled} />
              </div>
              {embEnabled && (
                <div className="flex flex-wrap gap-2 pt-1">
                  {propsList
                    .filter((p) => p.name.trim())
                    .map((p) => {
                      const active = embFields.includes(p.name);
                      return (
                        <button
                          key={p.name}
                          type="button"
                          onClick={() =>
                            setEmbFields((prev) =>
                              active
                                ? prev.filter((f) => f !== p.name)
                                : [...prev, p.name]
                            )
                          }
                          className={cn(
                            "rounded-md border px-2.5 py-1 text-xs transition-colors",
                            active
                              ? "border-primary bg-primary/15 text-primary font-medium"
                              : "border-border bg-card text-muted-foreground hover:text-foreground"
                          )}
                        >
                          {p.label || p.name} ({p.name})
                        </button>
                      );
                    })}
                </div>
              )}
            </section>

            <section className="space-y-3 rounded-xl border border-border p-4 bg-muted/15">
              <div className="flex items-center justify-between">
                <div>
                  <h4 className="text-xs font-semibold">4. 生命周期状态机 (state_config)</h4>
                  <p className="text-[11px] text-muted-foreground mt-0.5">
                    绑定一个 enum 属性作为状态机，严格校验或记录告警非法状态跳变
                  </p>
                </div>
                <Switch checked={stateEnabled} onCheckedChange={setStateEnabled} />
              </div>
              {stateEnabled && (
                <div className="space-y-3 pt-1">
                  {enumProps.length === 0 ? (
                    <p className="text-xs text-amber-600 dark:text-amber-400">
                      请先在上方属性列表中至少添加一个类型为{" "}
                      <code className="font-mono">enum</code> 的字段。
                    </p>
                  ) : (
                    <>
                      <div className="grid grid-cols-3 gap-3">
                        <div className="space-y-1">
                          <Label>状态字段</Label>
                          <SelectField
                            value={stateField}
                            onValueChange={setStateField}
                            options={enumProps.map((p) => ({
                              value: p.name,
                              label: `${p.label} (${p.name})`,
                            }))}
                          />
                        </div>
                        <div className="space-y-1">
                          <Label>初始状态</Label>
                          <SelectField
                            value={stateInitial}
                            onValueChange={setStateInitial}
                            options={selectedEnumValues.map((v) => ({
                              value: v,
                              label: v,
                            }))}
                          />
                        </div>
                        <div className="space-y-1">
                          <Label>校验模式</Label>
                          <SelectField
                            value={stateMode}
                            onValueChange={(v) => setStateMode(v as StateMode)}
                            options={[
                              { value: "strict", label: "strict（非法流转直接拦截）" },
                              { value: "warn", label: "warn（记录告警放行外部同步）" },
                            ]}
                          />
                        </div>
                      </div>

                      <div className="space-y-2">
                        <Label>允许的状态流转映射 (transitions)</Label>
                        <div className="space-y-1.5">
                          {selectedEnumValues.map((st) => (
                            <div key={st} className="grid grid-cols-12 items-center gap-2">
                              <div className="col-span-3 font-mono text-xs bg-card border border-border rounded px-2.5 py-1.5 truncate">
                                {st} →
                              </div>
                              <div className="col-span-9">
                                <Input
                                  value={transitionsText[st] || ""}
                                  onChange={(e) =>
                                    setTransitionsText((prev) => ({
                                      ...prev,
                                      [st]: e.target.value,
                                    }))
                                  }
                                  placeholder="允许流转的目标状态（逗号分隔，留空表示终态）"
                                  className="h-8 text-xs font-mono"
                                />
                              </div>
                            </div>
                          ))}
                        </div>
                      </div>
                    </>
                  )}
                </div>
              )}
            </section>
          </DialogBody>

          <DialogFooter>
            <Button variant="outline" size="sm" onClick={() => setModalOpen(false)}>
              取消
            </Button>
            <Button size="sm" onClick={handleSave} disabled={saving}>
              {saving ? "保存中..." : "保存配置"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
