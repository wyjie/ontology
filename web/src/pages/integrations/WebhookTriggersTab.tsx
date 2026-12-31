import {
  CheckCircle2,
  Copy,
  Edit3,
  Link2,
  Loader2,
  Plus,
  Send,
  Trash2,
  Webhook,
} from "lucide-react";
import { useMemo, useState } from "react";
import { ApiError } from "@/api/client";
import { integrationApi } from "@/api/integration";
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
  FieldMappingRule,
  LinkRule,
  WebhookInvokeOut,
  WebhookLinkDirection,
  WebhookTriggerOut,
} from "@/types/integration";
import type { LinkTypeOut, ObjectTypeOut } from "@/types/ontology";

interface MappingDraft {
  source: string;
  target: string;
  required: boolean;
  defaultVal: string;
  valueMapJson: string;
}

function buildSampleWebhookPayload(trigger: WebhookTriggerOut): Record<string, unknown> {
  const payload: Record<string, unknown> = {};
  const setNested = (path: string, val: unknown) => {
    const parts = path.split(".");
    let curr: Record<string, unknown> = payload;
    for (let i = 0; i < parts.length - 1; i++) {
      if (typeof curr[parts[i]] !== "object" || curr[parts[i]] === null) {
        curr[parts[i]] = {};
      }
      curr = curr[parts[i]] as Record<string, unknown>;
    }
    curr[parts[parts.length - 1]] = val;
  };

  setNested(trigger.external_id_path, `ERP_DEMO_${Math.floor(Math.random() * 900 + 100)}`);

  for (const m of trigger.field_mappings) {
    if (m.value_map && Object.keys(m.value_map).length > 0) {
      setNested(m.source, Object.keys(m.value_map)[0]);
    } else if (m.target.includes("price")) {
      setNested(m.source, 192.5);
    } else if (m.target.includes("room")) {
      setNested(m.source, 3);
    } else if (m.target.includes("area")) {
      setNested(m.source, 96.8);
    } else if (m.target === "title" || m.target === "name") {
      setNested(m.source, "幸福花园 9号楼1单元602（ERP模拟推送三居）");
    } else if (m.target === "orientation") {
      setNested(m.source, "南北通透");
    } else if (m.target === "floor_info") {
      setNested(m.source, "中楼层 / 共18层");
    } else if (m.target === "highlights") {
      setNested(m.source, "来自 ERP Webhook 实时推送测试房源，南北通透近地铁");
    } else {
      setNested(m.source, m.default ?? `sample_${m.target}`);
    }
  }

  for (const lr of trigger.link_rules) {
    if (lr.peer_object_type_code === "community") {
      setNested(lr.peer_external_id_path, "COMM_XINGFU");
    } else if (lr.peer_object_type_code === "employee") {
      setNested(lr.peer_external_id_path, "EMP_LIMING");
    } else if (lr.peer_object_type_code === "district") {
      setNested(lr.peer_external_id_path, "DIST_WANGJING");
    } else {
      setNested(lr.peer_external_id_path, `EXT_${lr.peer_object_type_code.toUpperCase()}_1`);
    }
  }

  return payload;
}

interface WebhookTriggersTabProps {
  items: WebhookTriggerOut[];
  objectTypes: ObjectTypeOut[];
  linkTypes: LinkTypeOut[];
  isAdmin: boolean;
  defaultApiKey: string;
  onRefresh: () => Promise<void>;
  onDeliveryCreated: () => Promise<void>;
}

export function WebhookTriggersTab({
  items,
  objectTypes,
  linkTypes,
  isAdmin,
  defaultApiKey,
  onRefresh,
  onDeliveryCreated,
}: WebhookTriggersTabProps) {
  const [editorOpen, setEditorOpen] = useState(false);
  const [editing, setEditing] = useState<WebhookTriggerOut | null>(null);
  const [saving, setSaving] = useState(false);

  // Editor form state
  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [targetTypeCode, setTargetTypeCode] = useState("");
  const [externalIdPath, setExternalIdPath] = useState("id");
  const [enabled, setEnabled] = useState(true);
  const [mappings, setMappings] = useState<MappingDraft[]>([]);
  const [linkRules, setLinkRules] = useState<LinkRule[]>([]);

  // 模拟推送测试器状态
  const [simTarget, setSimTarget] = useState<WebhookTriggerOut | null>(null);
  const [simApiKey, setSimApiKey] = useState("");
  const [simPayloadJson, setSimPayloadJson] = useState("{}");
  const [simSending, setSimSending] = useState(false);
  const [simResult, setSimResult] = useState<WebhookInvokeOut | null>(null);

  const otById = useMemo(
    () => new Map(objectTypes.map((o) => [o.id, o])),
    [objectTypes]
  );
  const selectedTargetOt = useMemo(
    () => objectTypes.find((o) => o.code === targetTypeCode) || null,
    [objectTypes, targetTypeCode]
  );

  const openCreate = () => {
    const firstOt = objectTypes[0];
    setEditing(null);
    setCode("");
    setName("");
    setDescription("");
    setTargetTypeCode(firstOt?.code || "");
    setExternalIdPath("external_id");
    setEnabled(true);
    setMappings([
      {
        source: "title",
        target: firstOt?.properties_schema[0]?.name || "",
        required: true,
        defaultVal: "",
        valueMapJson: "",
      },
    ]);
    setLinkRules([]);
    setEditorOpen(true);
  };

  const openEdit = (t: WebhookTriggerOut) => {
    const ot = otById.get(t.target_object_type_id);
    setEditing(t);
    setCode(t.code);
    setName(t.name);
    setDescription(t.description || "");
    setTargetTypeCode(ot?.code || "");
    setExternalIdPath(t.external_id_path);
    setEnabled(t.enabled);
    setMappings(
      t.field_mappings.map((m) => ({
        source: m.source,
        target: m.target,
        required: m.required,
        defaultVal: m.default !== undefined && m.default !== null ? String(m.default) : "",
        valueMapJson: m.value_map ? JSON.stringify(m.value_map) : "",
      }))
    );
    setLinkRules(t.link_rules.map((lr) => ({ ...lr })));
    setEditorOpen(true);
  };

  const handleSave = async () => {
    if (!name.trim() || !externalIdPath.trim() || (!editing && (!code.trim() || !targetTypeCode))) {
      toast.error("请完善触发器基础信息");
      return;
    }

    const field_mappings: FieldMappingRule[] = [];
    for (const m of mappings) {
      if (!m.source.trim() || !m.target.trim()) {
        toast.error("字段映射不完整", "每条映射必须填写上游路径与目标本体属性");
        return;
      }
      let value_map: Record<string, unknown> | null = null;
      if (m.valueMapJson.trim()) {
        try {
          value_map = JSON.parse(m.valueMapJson);
        } catch {
          toast.error("value_map 字典 JSON 无效", `属性 ${m.target} 的 value_map 不是合法 JSON`);
          return;
        }
      }
      field_mappings.push({
        source: m.source.trim(),
        target: m.target.trim(),
        required: m.required,
        default: m.defaultVal.trim() ? m.defaultVal.trim() : null,
        value_map,
      });
    }

    setSaving(true);
    try {
      if (editing) {
        await integrationApi.updateWebhookTrigger(editing.id, {
          name: name.trim(),
          description: description.trim() || null,
          external_id_path: externalIdPath.trim(),
          field_mappings,
          link_rules: linkRules,
          enabled,
        });
        toast.success("Webhook 触发器已更新", name.trim());
      } else {
        await integrationApi.createWebhookTrigger({
          code: code.trim(),
          name: name.trim(),
          description: description.trim() || null,
          target_object_type_code: targetTypeCode,
          external_id_path: externalIdPath.trim(),
          field_mappings,
          link_rules: linkRules,
          enabled,
        });
        toast.success("Webhook 触发器创建成功", name.trim());
      }
      setEditorOpen(false);
      await onRefresh();
    } catch (err) {
      toast.error("保存失败", err instanceof ApiError ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  };

  const handleToggleEnabled = async (t: WebhookTriggerOut, nextVal: boolean) => {
    try {
      await integrationApi.updateWebhookTrigger(t.id, { enabled: nextVal });
      toast.success(nextVal ? "已启用触发器" : "已停用触发器", t.name);
      await onRefresh();
    } catch (err) {
      toast.error("操作失败", err instanceof ApiError ? err.message : String(err));
    }
  };

  const handleDelete = async (t: WebhookTriggerOut) => {
    const ok = await confirm({
      title: `删除 Webhook 触发器「${t.name}」`,
      description: `确认删除触发器 ${t.code} 吗？删除后外部系统推送到 /api/hooks/${t.code} 将返回 404。`,
      confirmText: "确认删除",
      variant: "destructive",
    });
    if (!ok) return;
    try {
      await integrationApi.deleteWebhookTrigger(t.id);
      toast.success("已删除触发器", t.name);
      await onRefresh();
    } catch (err) {
      toast.error("删除失败", err instanceof ApiError ? err.message : String(err));
    }
  };

  const openSimulator = (t: WebhookTriggerOut) => {
    setSimTarget(t);
    setSimApiKey((prev) => prev || defaultApiKey);
    setSimPayloadJson(JSON.stringify(buildSampleWebhookPayload(t), null, 2));
    setSimResult(null);
  };

  const buildCurlSnippet = (t: WebhookTriggerOut) => {
    const origin = window.location.origin;
    const keyPlaceholder = simApiKey.trim() || "<YOUR_ONT_API_KEY>";
    const compactPayload = (() => {
      try {
        return JSON.stringify(JSON.parse(simPayloadJson));
      } catch {
        return simPayloadJson;
      }
    })();
    return `curl -X POST '${origin}/api/hooks/${t.code}' \\\n  -H 'Content-Type: application/json' \\\n  -H 'X-API-Key: ${keyPlaceholder}' \\\n  -d '${compactPayload}'`;
  };

  const handleRunSimulate = async () => {
    if (!simTarget) return;
    if (!simApiKey.trim()) {
      toast.error("请输入有效的租户 API Key", "可先到「API Key 管理」签发一把含 webhook:invoke 权限的密钥");
      return;
    }
    let payload: Record<string, unknown>;
    try {
      payload = JSON.parse(simPayloadJson);
    } catch {
      toast.error("模拟报文 JSON 格式无效");
      return;
    }

    setSimSending(true);
    setSimResult(null);
    try {
      const res = await integrationApi.invokeWebhook(simTarget.code, simApiKey, payload);
      setSimResult(res);
      toast.success(
        res.created ? "模拟推送成功：已新建本体实例" : "模拟推送成功：已幂等更新本体实例",
        `external_id=${res.external_id} · 自动建边 ${res.linked_ids.length} 条`
      );
      await onDeliveryCreated();
    } catch (err) {
      toast.error("模拟推送失败", err instanceof ApiError ? err.message : String(err));
      await onDeliveryCreated();
    } finally {
      setSimSending(false);
    }
  };

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between gap-3 flex-wrap">
        <div>
          <h2 className="text-sm font-semibold">入站 Webhook 同步触发器</h2>
          <p className="text-xs text-muted-foreground mt-0.5">
            零代码映射外部业务系统 JSON 报文到企业本体属性与关系连线，支持幂等 Upsert 与在线模拟发包测试（共 {items.length} 条）
          </p>
        </div>
        {isAdmin && (
          <Button size="sm" onClick={openCreate} disabled={objectTypes.length === 0}>
            <Plus className="h-3.5 w-3.5" />
            新建 Webhook 触发器
          </Button>
        )}
      </div>

      {items.length === 0 ? (
        <Card>
          <EmptyState
            icon={<Webhook className="h-6 w-6" />}
            title="暂无 Webhook 触发器"
            description="配置入站触发器后，ERP / HR / CRM 即可实时向本体推送增量变更数据。"
          />
        </Card>
      ) : (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          {items.map((t) => {
            const targetOt = otById.get(t.target_object_type_id);
            return (
              <Card
                key={t.id}
                className="flex flex-col overflow-hidden hover:border-primary/40 hover:shadow-md transition-all"
              >
                <div className="p-4 flex-1 flex flex-col gap-3">
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0 space-y-1.5">
                      <div className="flex items-center gap-2 flex-wrap">
                        <Webhook className="h-4 w-4 text-primary shrink-0" />
                        <h3 className="text-sm font-semibold">{t.name}</h3>
                        <Badge variant="outline" className="font-mono text-[10px]">
                          {targetOt?.name || "未知类型"}
                        </Badge>
                      </div>
                      <div className="font-mono text-[11px] text-primary bg-primary/8 rounded px-2 py-0.5 inline-block">
                        POST /api/hooks/{t.code}
                      </div>
                      <p className="text-xs text-muted-foreground leading-relaxed line-clamp-2 min-h-[20px]">
                        {t.description || "暂无触发器描述"}
                      </p>
                    </div>

                    <div className="flex items-center gap-1.5 shrink-0">
                      {isAdmin && (
                        <Switch
                          checked={t.enabled}
                          onCheckedChange={(v) => handleToggleEnabled(t, v)}
                        />
                      )}
                    </div>
                  </div>

                  <div className="mt-auto flex flex-wrap gap-1.5 text-[11px] pt-1">
                    <Badge variant="secondary" className="font-mono">
                      主键路径: {t.external_id_path}
                    </Badge>
                    <Badge variant="secondary">
                      {t.field_mappings.length} 条字段映射
                    </Badge>
                    <Badge variant="info" className="gap-1">
                      <Link2 className="h-2.5 w-2.5" />
                      {t.link_rules.length} 条自动建边
                    </Badge>
                  </div>
                </div>

                <div className="mt-auto flex items-center justify-end gap-2 px-4 py-2.5 border-t border-border bg-muted/25">
                  <Button
                    size="xs"
                    onClick={() => openSimulator(t)}
                    disabled={!t.enabled}
                  >
                    <Send className="h-3 w-3" />
                    模拟外部推送
                  </Button>
                  {isAdmin && (
                    <>
                      <Button
                        size="xs"
                        variant="outline"
                        onClick={() => openEdit(t)}
                      >
                        <Edit3 className="h-3 w-3" />
                        编辑规则
                      </Button>
                      <Button
                        size="icon"
                        variant="ghost"
                        className="h-7 w-7 text-muted-foreground hover:text-destructive"
                        onClick={() => handleDelete(t)}
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </Button>
                    </>
                  )}
                </div>
              </Card>
            );
          })}
        </div>
      )}

      {/* 可视化规则编辑器抽屉 */}
      <Dialog open={editorOpen} onOpenChange={setEditorOpen}>
        <DialogContent size="sheet-wide">
          <DialogHeader>
            <DialogTitle>
              {editing ? `编辑 Webhook 触发器：${editing.name}` : "新建 Webhook 同步触发器"}
            </DialogTitle>
            <DialogDescription>
              支持上游点号路径取值（如 <code className="font-mono">data.house.price</code>）、枚举字典翻译{" "}
              <code className="font-mono">value_map</code> 及多条自动建边规则。
            </DialogDescription>
          </DialogHeader>

          <DialogBody className="space-y-6">
            {/* 基础信息 */}
            <section className="space-y-3">
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div className="space-y-1.5">
                  <Label>触发器编码 (code) *</Label>
                  <Input
                    value={code}
                    disabled={Boolean(editing)}
                    onChange={(e) => setCode(e.target.value)}
                    placeholder="如 erp_house_sync"
                    className="font-mono text-xs"
                  />
                </div>
                <div className="space-y-1.5">
                  <Label>触发器名称 *</Label>
                  <Input
                    value={name}
                    onChange={(e) => setName(e.target.value)}
                    placeholder="如 ERP 房源增量同步"
                    className="text-xs"
                  />
                </div>
                <div className="space-y-1.5">
                  <Label>目标对象类型 *</Label>
                  <SelectField
                    disabled={Boolean(editing)}
                    value={targetTypeCode}
                    onValueChange={setTargetTypeCode}
                    className="text-xs"
                    options={objectTypes.map((ot) => ({
                      value: ot.code,
                      label: `${ot.name} (${ot.code})`,
                    }))}
                  />
                </div>
                <div className="space-y-1.5">
                  <Label>外部主键提取路径 (external_id_path) *</Label>
                  <Input
                    value={externalIdPath}
                    onChange={(e) => setExternalIdPath(e.target.value)}
                    placeholder="如 erp_house_code 或 data.id"
                    className="font-mono text-xs"
                  />
                </div>
              </div>
              <div className="space-y-1.5">
                <Label>业务说明</Label>
                <Input
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                  className="text-xs"
                />
              </div>
            </section>

            {/* 字段映射列表 */}
            <section className="space-y-2.5">
              <div className="flex items-center justify-between">
                <Label>1. 字段映射规则 (field_mappings)</Label>
                <Button
                  type="button"
                  size="xs"
                  variant="outline"
                  onClick={() =>
                    setMappings((prev) => [
                      ...prev,
                      {
                        source: "",
                        target: selectedTargetOt?.properties_schema[0]?.name || "",
                        required: false,
                        defaultVal: "",
                        valueMapJson: "",
                      },
                    ])
                  }
                >
                  <Plus className="h-3 w-3" />
                  添加字段映射
                </Button>
              </div>

              <div className="space-y-2">
                {mappings.map((row, idx) => (
                  <div
                    key={idx}
                    className="rounded-lg border border-border bg-muted/20 p-2.5 space-y-2"
                  >
                    <div className="grid grid-cols-12 gap-2 items-center">
                      <Input
                        className="col-span-4 h-8 text-xs font-mono"
                        placeholder="上游路径 (price_wan)"
                        value={row.source}
                        onChange={(e) =>
                          setMappings((prev) =>
                            prev.map((r, i) =>
                              i === idx ? { ...r, source: e.target.value } : r
                            )
                          )
                        }
                      />
                      <div className="col-span-4">
                        {selectedTargetOt ? (
                          <SelectField
                            className="h-8 text-xs font-mono"
                            value={row.target}
                            onValueChange={(v) =>
                              setMappings((prev) =>
                                prev.map((r, i) =>
                                  i === idx ? { ...r, target: v } : r
                                )
                              )
                            }
                            placeholder="-- 目标本体属性 --"
                            options={[
                              { value: "", label: "-- 目标本体属性 --" },
                              ...selectedTargetOt.properties_schema.map((p) => ({
                                value: p.name,
                                label: `${p.label} (${p.name})`,
                              })),
                            ]}
                          />
                        ) : (
                          <Input
                            className="h-8 text-xs font-mono"
                            placeholder="目标属性名"
                            value={row.target}
                            onChange={(e) =>
                              setMappings((prev) =>
                                prev.map((r, i) =>
                                  i === idx ? { ...r, target: e.target.value } : r
                                )
                              )
                            }
                          />
                        )}
                      </div>
                      <Input
                        className="col-span-2 h-8 text-xs"
                        placeholder="默认值"
                        value={row.defaultVal}
                        onChange={(e) =>
                          setMappings((prev) =>
                            prev.map((r, i) =>
                              i === idx ? { ...r, defaultVal: e.target.value } : r
                            )
                          )
                        }
                      />
                      <div className="col-span-1 flex justify-center">
                        <Switch
                          checked={row.required}
                          onCheckedChange={(v) =>
                            setMappings((prev) =>
                              prev.map((r, i) => (i === idx ? { ...r, required: v } : r))
                            )
                          }
                        />
                      </div>
                      <div className="col-span-1 flex justify-end">
                        <Button
                          type="button"
                          size="icon"
                          variant="ghost"
                          className="h-7 w-7 text-muted-foreground hover:text-destructive"
                          onClick={() =>
                            setMappings((prev) => prev.filter((_, i) => i !== idx))
                          }
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </Button>
                      </div>
                    </div>
                    <Input
                      className="h-7 text-[11px] font-mono"
                      placeholder='可选值翻译字典 value_map JSON，如 {"在售":"listed","已定":"reserved"}'
                      value={row.valueMapJson}
                      onChange={(e) =>
                        setMappings((prev) =>
                          prev.map((r, i) =>
                            i === idx ? { ...r, valueMapJson: e.target.value } : r
                          )
                        )
                      }
                    />
                  </div>
                ))}
              </div>
            </section>

            {/* 自动建边规则 */}
            <section className="space-y-2.5">
              <div className="flex items-center justify-between">
                <Label>2. 自动建边规则 (link_rules)</Label>
                <Button
                  type="button"
                  size="xs"
                  variant="outline"
                  onClick={() =>
                    setLinkRules((prev) => [
                      ...prev,
                      {
                        link_type_code: linkTypes[0]?.code || "",
                        direction: "in",
                        peer_object_type_code: objectTypes[0]?.code || "",
                        peer_external_id_path: "",
                        ignore_missing_peer: true,
                        replace_existing: true,
                      },
                    ])
                  }
                >
                  <Plus className="h-3 w-3" />
                  添加建边规则
                </Button>
              </div>

              {linkRules.map((lr, idx) => (
                <div
                  key={idx}
                  className="rounded-lg border border-border bg-muted/20 p-3 space-y-2 text-xs"
                >
                  <div className="grid grid-cols-12 gap-2 items-center">
                    <div className="col-span-4">
                      <SelectField
                        className="h-8 text-xs font-mono"
                        value={lr.link_type_code}
                        onValueChange={(v) =>
                          setLinkRules((prev) =>
                            prev.map((r, i) =>
                              i === idx ? { ...r, link_type_code: v } : r
                            )
                          )
                        }
                        options={linkTypes.map((lt) => ({
                          value: lt.code,
                          label: `${lt.name} (${lt.code})`,
                        }))}
                      />
                    </div>
                    <div className="col-span-2">
                      <SelectField
                        className="h-8 text-xs"
                        value={lr.direction}
                        onValueChange={(v) =>
                          setLinkRules((prev) =>
                            prev.map((r, i) =>
                              i === idx
                                ? { ...r, direction: v as WebhookLinkDirection }
                                : r
                            )
                          )
                        }
                        options={[
                          { value: "in", label: "对端 → 当前" },
                          { value: "out", label: "当前 → 对端" },
                        ]}
                      />
                    </div>
                    <div className="col-span-3">
                      <SelectField
                        className="h-8 text-xs font-mono"
                        value={lr.peer_object_type_code}
                        onValueChange={(v) =>
                          setLinkRules((prev) =>
                            prev.map((r, i) =>
                              i === idx ? { ...r, peer_object_type_code: v } : r
                            )
                          )
                        }
                        options={objectTypes.map((ot) => ({
                          value: ot.code,
                          label: `${ot.name} (${ot.code})`,
                        }))}
                      />
                    </div>
                    <Input
                      className="col-span-2 h-8 text-xs font-mono"
                      placeholder="对端主键路径"
                      value={lr.peer_external_id_path}
                      onChange={(e) =>
                        setLinkRules((prev) =>
                          prev.map((r, i) =>
                            i === idx
                              ? { ...r, peer_external_id_path: e.target.value }
                              : r
                          )
                        )
                      }
                    />
                    <div className="col-span-1 flex justify-end">
                      <Button
                        type="button"
                        size="icon"
                        variant="ghost"
                        className="h-7 w-7 text-muted-foreground hover:text-destructive"
                        onClick={() =>
                          setLinkRules((prev) => prev.filter((_, i) => i !== idx))
                        }
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </Button>
                    </div>
                  </div>
                  <div className="flex items-center gap-5 text-[11px] text-muted-foreground">
                    <label className="flex items-center gap-1.5 cursor-pointer">
                      <Switch
                        checked={lr.replace_existing}
                        onCheckedChange={(v) =>
                          setLinkRules((prev) =>
                            prev.map((r, i) =>
                              i === idx ? { ...r, replace_existing: v } : r
                            )
                          )
                        }
                      />
                      替换同方向旧边 (replace_existing)
                    </label>
                    <label className="flex items-center gap-1.5 cursor-pointer">
                      <Switch
                        checked={lr.ignore_missing_peer}
                        onCheckedChange={(v) =>
                          setLinkRules((prev) =>
                            prev.map((r, i) =>
                              i === idx ? { ...r, ignore_missing_peer: v } : r
                            )
                          )
                        }
                      />
                      对端缺失时静默跳过 (ignore_missing_peer)
                    </label>
                  </div>
                </div>
              ))}
            </section>
          </DialogBody>

          <DialogFooter>
            <Button variant="outline" size="sm" onClick={() => setEditorOpen(false)}>
              取消
            </Button>
            <Button size="sm" onClick={handleSave} disabled={saving}>
              {saving ? "保存中..." : "保存规则"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* 在线模拟外部推送测试器弹窗 */}
      <Dialog open={Boolean(simTarget)} onOpenChange={(o) => !o && setSimTarget(null)}>
        <DialogContent size="lg">
          <DialogHeader>
            <DialogTitle>模拟外部系统 Webhook 推送：{simTarget?.name}</DialogTitle>
            <DialogDescription>
              真实调用 <code className="font-mono">POST /api/hooks/{simTarget?.code}</code>，自动执行字段映射、Upsert 本体、自动建边、异步向量化并写入 Delivery 审计日志。
            </DialogDescription>
          </DialogHeader>

          {simTarget && (
            <DialogBody className="space-y-4">
              <div className="space-y-1.5">
                <Label>X-API-Key 凭证 *</Label>
                <Input
                  value={simApiKey}
                  onChange={(e) => setSimApiKey(e.target.value)}
                  placeholder="粘贴含 webhook:invoke 权限的 ont_... 明文密钥"
                  className="font-mono text-xs"
                />
              </div>

              <div className="space-y-1.5">
                <div className="flex items-center justify-between">
                  <Label>模拟上游业务报文 (JSON Payload)</Label>
                  <Button
                    type="button"
                    size="xs"
                    variant="outline"
                    onClick={async () => {
                      await navigator.clipboard.writeText(buildCurlSnippet(simTarget));
                      toast.success("已复制 curl 命令");
                    }}
                  >
                    <Copy className="h-3 w-3" />
                    复制 curl 示例
                  </Button>
                </div>
                <Textarea
                  value={simPayloadJson}
                  onChange={(e) => setSimPayloadJson(e.target.value)}
                  className="font-mono text-xs min-h-[190px] leading-relaxed"
                />
              </div>

              {simResult && (
                <div className="rounded-xl border border-emerald-500/35 bg-emerald-500/5 p-3.5 space-y-2 text-xs">
                  <div className="flex items-center gap-2 font-semibold text-emerald-700 dark:text-emerald-300">
                    <CheckCircle2 className="h-4 w-4" />
                    {simResult.created ? "新建本体实例成功" : "幂等更新本体实例成功"}
                    <Badge variant="success" className="font-mono text-[10px]">
                      embedding: {simResult.embedding_status}
                    </Badge>
                  </div>
                  <pre className="rounded bg-card border border-border p-2.5 font-mono text-[11px] overflow-x-auto max-h-44">
                    {JSON.stringify(simResult, null, 2)}
                  </pre>
                </div>
              )}
            </DialogBody>
          )}

          <DialogFooter>
            <Button variant="outline" size="sm" onClick={() => setSimTarget(null)}>
              关闭
            </Button>
            <Button size="sm" onClick={handleRunSimulate} disabled={simSending}>
              {simSending ? (
                <>
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  推送中...
                </>
              ) : (
                <>
                  <Send className="h-3.5 w-3.5" />
                  立即发送测试请求
                </>
              )}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
