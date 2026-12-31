import { ArrowRight, Edit3, Link2, Plus, Trash2 } from "lucide-react";
import { useMemo, useState } from "react";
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
import { confirm } from "@/stores/confirmStore";
import { toast } from "@/stores/toastStore";
import type {
  Cardinality,
  LinkTypeOut,
  ObjectTypeOut,
  PropertyDefinition,
  PropertyType,
} from "@/types/ontology";

const EDGE_PROP_TYPES: PropertyType[] = [
  "string",
  "int",
  "float",
  "bool",
  "date",
  "enum",
  "array",
  "json",
];

interface EdgePropRow {
  name: string;
  label: string;
  type: PropertyType;
  required: boolean;
  enumText: string;
}

const CARDINALITY_TEXT: Record<Cardinality, string> = {
  one_to_one: "一对一 (1 : 1)",
  one_to_many: "一对多 (1 : N)",
  many_to_many: "多对多 (N : N)",
};

interface LinkTypesTabProps {
  items: LinkTypeOut[];
  objectTypes: ObjectTypeOut[];
  isAdmin: boolean;
  onRefresh: () => Promise<void>;
}

export function LinkTypesTab({
  items,
  objectTypes,
  isAdmin,
  onRefresh,
}: LinkTypesTabProps) {
  const [modalOpen, setModalOpen] = useState(false);
  const [editing, setEditing] = useState<LinkTypeOut | null>(null);
  const [saving, setSaving] = useState(false);

  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  const [reverseName, setReverseName] = useState("");
  const [description, setDescription] = useState("");
  const [sourceTypeId, setSourceTypeId] = useState("");
  const [targetTypeId, setTargetTypeId] = useState("");
  const [cardinality, setCardinality] = useState<Cardinality>("one_to_many");
  const [edgeProps, setEdgeProps] = useState<EdgePropRow[]>([]);

  const otMap = useMemo(
    () => new Map(objectTypes.map((ot) => [ot.id, ot])),
    [objectTypes]
  );

  const openCreate = () => {
    setEditing(null);
    setCode("");
    setName("");
    setReverseName("");
    setDescription("");
    setSourceTypeId(objectTypes[0]?.id || "");
    setTargetTypeId(objectTypes[1]?.id || objectTypes[0]?.id || "");
    setCardinality("one_to_many");
    setEdgeProps([]);
    setModalOpen(true);
  };

  const openEdit = (lt: LinkTypeOut) => {
    setEditing(lt);
    setCode(lt.code);
    setName(lt.name);
    setReverseName(lt.reverse_name || "");
    setDescription(lt.description || "");
    setSourceTypeId(lt.source_type_id);
    setTargetTypeId(lt.target_type_id);
    setCardinality(lt.cardinality);
    setEdgeProps(
      (lt.properties_schema || []).map((p) => ({
        name: p.name,
        label: p.label,
        type: p.type,
        required: p.required,
        enumText: (p.enum_values || []).join(", "),
      }))
    );
    setModalOpen(true);
  };

  const handleSave = async () => {
    if (!name.trim() || (!editing && (!code.trim() || !sourceTypeId || !targetTypeId))) {
      toast.error("请完善关系类型配置");
      return;
    }

    const properties_schema: PropertyDefinition[] = [];
    for (const r of edgeProps) {
      if (!r.name.trim() || !r.label.trim()) {
        toast.error("边属性定义不完整", "每条边属性均需填写字段名和展示名");
        return;
      }
      const enumVals =
        r.type === "enum"
          ? r.enumText
              .split(/[,，]/)
              .map((s) => s.trim())
              .filter(Boolean)
          : null;
      if (r.type === "enum" && (!enumVals || enumVals.length === 0)) {
        toast.error(`边属性「${r.label}」为枚举类型，请填写可选值（逗号分隔）`);
        return;
      }
      properties_schema.push({
        name: r.name.trim(),
        label: r.label.trim(),
        type: r.type,
        required: r.required,
        enum_values: enumVals,
      });
    }

    setSaving(true);
    try {
      if (editing) {
        await ontologyApi.updateLinkType(editing.id, {
          name: name.trim(),
          reverse_name: reverseName.trim() || null,
          description: description.trim() || null,
          cardinality,
          properties_schema,
        });
        toast.success("关系类型已更新", name.trim());
      } else {
        await ontologyApi.createLinkType({
          code: code.trim(),
          name: name.trim(),
          reverse_name: reverseName.trim() || null,
          description: description.trim() || null,
          source_type_id: sourceTypeId,
          target_type_id: targetTypeId,
          cardinality,
          properties_schema,
        });
        toast.success("关系类型创建成功", name.trim());
      }
      setModalOpen(false);
      await onRefresh();
    } catch (err) {
      toast.error("保存失败", err instanceof ApiError ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async (lt: LinkTypeOut) => {
    const ok = await confirm({
      title: `删除关系类型「${lt.name}」`,
      description: `确认删除关系类型 ${lt.code} 吗？若仍存在对应关系边，后端将拦截删除。`,
      confirmText: "确认删除",
      variant: "destructive",
    });
    if (!ok) return;
    try {
      await ontologyApi.deleteLinkType(lt.id);
      toast.success("已删除关系类型", lt.name);
      await onRefresh();
    } catch (err) {
      toast.error("删除失败", err instanceof ApiError ? err.message : String(err));
    }
  };

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-sm font-semibold">关系类型 (LinkType)</h2>
          <p className="text-xs text-muted-foreground mt-0.5">
            定义实体间有向语义连线及 1:1 / 1:N / N:N 基数约束（共 {items.length} 条）
          </p>
        </div>
        {isAdmin && (
          <Button
            size="sm"
            onClick={openCreate}
            disabled={objectTypes.length === 0}
          >
            <Plus className="h-3.5 w-3.5" />
            新建关系类型
          </Button>
        )}
      </div>

      {items.length === 0 ? (
        <Card>
          <EmptyState
            icon={<Link2 className="h-6 w-6" />}
            title="暂无关系类型"
            description="在对象类型之间建立 LinkType，让图谱与 AI 智能体能够沿关系进行多跳推理。"
          />
        </Card>
      ) : (
        <Card className="overflow-hidden">
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead>
                <tr className="border-b border-border bg-muted/40 text-left text-muted-foreground">
                  <th className="px-4 py-2.5 font-medium">关系名称 / 编码</th>
                  <th className="px-4 py-2.5 font-medium">关系拓扑</th>
                  <th className="px-4 py-2.5 font-medium">基数约束</th>
                  <th className="px-4 py-2.5 font-medium">边属性 (Edge Props)</th>
                  <th className="px-4 py-2.5 font-medium">反向名称</th>
                  <th className="px-4 py-2.5 font-medium">说明</th>
                  {isAdmin && <th className="px-4 py-2.5 font-medium text-right">操作</th>}
                </tr>
              </thead>
              <tbody className="divide-y divide-border/60">
                {items.map((lt) => {
                  const src = otMap.get(lt.source_type_id);
                  const tgt = otMap.get(lt.target_type_id);
                  return (
                    <tr key={lt.id} className="hover:bg-muted/25 transition-colors">
                      <td className="px-4 py-3">
                        <div className="font-medium text-foreground">{lt.name}</div>
                        <div className="font-mono text-[10px] text-muted-foreground mt-0.5">
                          {lt.code}
                        </div>
                      </td>
                      <td className="px-4 py-3">
                        <div className="inline-flex items-center gap-1.5">
                          <Badge variant="outline">{src?.name || "未知"}</Badge>
                          <ArrowRight className="h-3 w-3 text-muted-foreground" />
                          <Badge variant="outline">{tgt?.name || "未知"}</Badge>
                        </div>
                      </td>
                      <td className="px-4 py-3">
                        <Badge variant="secondary" className="font-mono">
                          {CARDINALITY_TEXT[lt.cardinality] || lt.cardinality}
                        </Badge>
                      </td>
                      <td className="px-4 py-3">
                        {lt.properties_schema && lt.properties_schema.length > 0 ? (
                          <div className="flex flex-wrap gap-1">
                            {lt.properties_schema.map((p) => (
                              <Badge
                                key={p.name}
                                variant="info"
                                className="font-mono text-[10px]"
                              >
                                {p.label} ({p.name})
                              </Badge>
                            ))}
                          </div>
                        ) : (
                          <span className="text-muted-foreground">—</span>
                        )}
                      </td>
                      <td className="px-4 py-3 text-muted-foreground">
                        {lt.reverse_name || "—"}
                      </td>
                      <td className="px-4 py-3 text-muted-foreground max-w-xs truncate">
                        {lt.description || "—"}
                      </td>
                      {isAdmin && (
                        <td className="px-4 py-3 text-right">
                          <div className="inline-flex items-center gap-1">
                            <Button
                              variant="ghost"
                              size="icon"
                              className="h-7 w-7"
                              onClick={() => openEdit(lt)}
                            >
                              <Edit3 className="h-3.5 w-3.5" />
                            </Button>
                            <Button
                              variant="ghost"
                              size="icon"
                              className="h-7 w-7 text-muted-foreground hover:text-destructive"
                              onClick={() => handleDelete(lt)}
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                            </Button>
                          </div>
                        </td>
                      )}
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </Card>
      )}

      <Dialog open={modalOpen} onOpenChange={setModalOpen}>
        <DialogContent size="md">
          <DialogHeader>
            <DialogTitle>
              {editing ? `编辑关系类型：${editing.name}` : "新建关系类型 (LinkType)"}
            </DialogTitle>
            <DialogDescription>
              一对多约束含义为「1 个起点 → N 个终点」（每个终点最多关联 1 个起点）。
            </DialogDescription>
          </DialogHeader>
          <DialogBody className="space-y-3.5">
            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-1.5">
                <Label>关系编码 (code) *</Label>
                <Input
                  value={code}
                  disabled={Boolean(editing)}
                  onChange={(e) => setCode(e.target.value)}
                  placeholder="如 community_has_house"
                  className="font-mono"
                />
              </div>
              <div className="space-y-1.5">
                <Label>基数约束</Label>
                <SelectField
                  value={cardinality}
                  onValueChange={(v) => setCardinality(v as Cardinality)}
                  options={[
                    { value: "one_to_many", label: "一对多 (one_to_many)" },
                    { value: "one_to_one", label: "一对一 (one_to_one)" },
                    { value: "many_to_many", label: "多对多 (many_to_many)" },
                  ]}
                />
              </div>
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-1.5">
                <Label>正向关系名称 *</Label>
                <Input
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="例如：包含房源"
                />
              </div>
              <div className="space-y-1.5">
                <Label>反向关系名称</Label>
                <Input
                  value={reverseName}
                  onChange={(e) => setReverseName(e.target.value)}
                  placeholder="例如：所属小区"
                />
              </div>
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-1.5">
                <Label>起点对象类型 (Source) *</Label>
                <SelectField
                  disabled={Boolean(editing)}
                  value={sourceTypeId}
                  onValueChange={setSourceTypeId}
                  options={objectTypes.map((ot) => ({
                    value: ot.id,
                    label: `${ot.name} (${ot.code})`,
                  }))}
                />
              </div>
              <div className="space-y-1.5">
                <Label>终点对象类型 (Target) *</Label>
                <SelectField
                  disabled={Boolean(editing)}
                  value={targetTypeId}
                  onValueChange={setTargetTypeId}
                  options={objectTypes.map((ot) => ({
                    value: ot.id,
                    label: `${ot.name} (${ot.code})`,
                  }))}
                />
              </div>
            </div>

            <div className="space-y-1.5">
              <Label>关系说明</Label>
              <Textarea
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                placeholder="说明该关系在业务中的含义..."
              />
            </div>

            {/* 关系边属性定义 (properties_schema) */}
            <div className="space-y-2 pt-1 border-t border-border">
              <div className="flex items-center justify-between">
                <div>
                  <Label>关系边属性定义 (properties_schema，可选)</Label>
                  <p className="text-[11px] text-muted-foreground mt-0.5">
                    适合多对多关系上的上下文属性（如项目↔开发关系上的「负责模块 / 职责角色」）
                  </p>
                </div>
                <Button
                  type="button"
                  size="xs"
                  variant="outline"
                  onClick={() =>
                    setEdgeProps((prev) => [
                      ...prev,
                      { name: "", label: "", type: "string", required: false, enumText: "" },
                    ])
                  }
                >
                  <Plus className="h-3 w-3" />
                  添加边属性
                </Button>
              </div>
              {edgeProps.map((row, idx) => (
                <div
                  key={idx}
                  className="rounded-lg border border-border bg-muted/15 p-2 space-y-2"
                >
                  <div className="grid grid-cols-12 gap-2 items-center">
                    <Input
                      className="col-span-3 h-8 text-xs font-mono"
                      placeholder="字段名 如 modules"
                      value={row.name}
                      onChange={(e) =>
                        setEdgeProps((prev) =>
                          prev.map((r, i) => (i === idx ? { ...r, name: e.target.value } : r))
                        )
                      }
                    />
                    <Input
                      className="col-span-4 h-8 text-xs"
                      placeholder="展示名 如 负责模块"
                      value={row.label}
                      onChange={(e) =>
                        setEdgeProps((prev) =>
                          prev.map((r, i) => (i === idx ? { ...r, label: e.target.value } : r))
                        )
                      }
                    />
                    <div className="col-span-3">
                      <SelectField
                        className="h-8 text-xs font-mono"
                        value={row.type}
                        onValueChange={(v) =>
                          setEdgeProps((prev) =>
                            prev.map((r, i) =>
                              i === idx ? { ...r, type: v as PropertyType } : r
                            )
                          )
                        }
                        options={EDGE_PROP_TYPES.map((t) => ({ value: t, label: t }))}
                      />
                    </div>
                    <div className="col-span-1 flex justify-center" title="是否必填">
                      <Switch
                        checked={row.required}
                        onCheckedChange={(v) =>
                          setEdgeProps((prev) =>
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
                          setEdgeProps((prev) => prev.filter((_, i) => i !== idx))
                        }
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </Button>
                    </div>
                  </div>
                  {row.type === "enum" && (
                    <Input
                      className="h-7 text-xs"
                      placeholder="枚举可选值（逗号分隔，如 owner, contributor）"
                      value={row.enumText}
                      onChange={(e) =>
                        setEdgeProps((prev) =>
                          prev.map((r, i) =>
                            i === idx ? { ...r, enumText: e.target.value } : r
                          )
                        )
                      }
                    />
                  )}
                </div>
              ))}
            </div>
          </DialogBody>
          <DialogFooter>
            <Button variant="outline" size="sm" onClick={() => setModalOpen(false)}>
              取消
            </Button>
            <Button size="sm" onClick={handleSave} disabled={saving}>
              {saving ? "保存中..." : "保存"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
