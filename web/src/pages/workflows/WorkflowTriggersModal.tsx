import { BellRing, Loader2, Plus, Trash2 } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { ApiError } from "@/api/client";
import { workflowApi } from "@/api/workflow";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input, Label, Textarea } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { confirm } from "@/stores/confirmStore";
import { toast } from "@/stores/toastStore";
import type { ObjectTypeOut } from "@/types/ontology";
import type {
  SubscribedEventType,
  WorkflowOut,
  WorkflowTriggerOut,
} from "@/types/workflow";

const EVENT_TYPES: { value: SubscribedEventType; label: string }[] = [
  { value: "object.created", label: "对象新建 (object.created)" },
  { value: "object.updated", label: "对象更新 (object.updated)" },
  { value: "object.state_changed", label: "状态流转 (object.state_changed)" },
  { value: "link.created", label: "关系建边 (link.created)" },
  { value: "action.executed", label: "动作执行 (action.executed)" },
];

interface WorkflowTriggersModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  workflow: WorkflowOut | null;
  objectTypes: ObjectTypeOut[];
  isAdmin: boolean;
}

export function WorkflowTriggersModal({
  open,
  onOpenChange,
  workflow,
  objectTypes,
  isAdmin,
}: WorkflowTriggersModalProps) {
  const [triggers, setTriggers] = useState<WorkflowTriggerOut[]>([]);
  const [loading, setLoading] = useState(false);
  const [showCreate, setShowCreate] = useState(false);
  const [saving, setSaving] = useState(false);

  const [name, setName] = useState("");
  const [eventType, setEventType] = useState<SubscribedEventType>("object.state_changed");
  const [objectTypeCode, setObjectTypeCode] = useState("");
  const [filterJson, setFilterJson] = useState('{"to_state": "listed"}');
  const [mappingJson, setMappingJson] = useState(
    '{\n  "house_id": "{{object_id}}",\n  "reason": "本体事件自动触发"\n}'
  );

  const loadTriggers = useCallback(async () => {
    if (!workflow) return;
    setLoading(true);
    try {
      const list = await workflowApi.listTriggers(workflow.id);
      setTriggers(list);
    } catch (err) {
      toast.error("加载触发器失败", err instanceof ApiError ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, [workflow]);

  useEffect(() => {
    if (open && workflow) {
      loadTriggers();
    }
  }, [open, workflow, loadTriggers]);

  const handleToggle = async (t: WorkflowTriggerOut, enabled: boolean) => {
    try {
      await workflowApi.updateTrigger(t.id, { enabled });
      setTriggers((prev) =>
        prev.map((item) => (item.id === t.id ? { ...item, enabled } : item))
      );
      toast.success(enabled ? "已启用事件触发器" : "已停用事件触发器", t.name);
    } catch (err) {
      toast.error("更新失败", err instanceof ApiError ? err.message : String(err));
    }
  };

  const handleDelete = async (t: WorkflowTriggerOut) => {
    const ok = await confirm({
      title: `删除事件触发器「${t.name}」`,
      description: "删除后对应本体变更事件将不再自动派发执行该流程。",
      confirmText: "确认删除",
      variant: "destructive",
    });
    if (!ok) return;
    try {
      await workflowApi.deleteTrigger(t.id);
      toast.success("已删除触发器", t.name);
      await loadTriggers();
    } catch (err) {
      toast.error("删除失败", err instanceof ApiError ? err.message : String(err));
    }
  };

  const handleCreate = async () => {
    if (!workflow || !name.trim()) {
      toast.error("请填写触发器名称");
      return;
    }
    let filter_condition: Record<string, unknown> | null = null;
    let input_mapping: Record<string, unknown> = {};
    try {
      if (filterJson.trim()) filter_condition = JSON.parse(filterJson);
      if (mappingJson.trim()) input_mapping = JSON.parse(mappingJson);
    } catch {
      toast.error("过滤条件或入参映射不是合法 JSON");
      return;
    }

    setSaving(true);
    try {
      await workflowApi.createTrigger(workflow.id, {
        name: name.trim(),
        event_type: eventType,
        object_type_code: objectTypeCode || null,
        filter_condition,
        input_mapping,
        enabled: true,
      });
      toast.success("事件触发器创建成功", name.trim());
      setName("");
      setShowCreate(false);
      await loadTriggers();
    } catch (err) {
      toast.error("创建失败", err instanceof ApiError ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  };

  const otNameById = new Map(objectTypes.map((o) => [o.id, `${o.name} (${o.code})`]));

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent size="sheet">
        <DialogHeader>
          <DialogTitle>本体事件触发器：{workflow?.name}</DialogTitle>
          <DialogDescription>
            当租户本体发生指定变更事件时，自动派发至 <code className="font-mono">agent-runtime</code> 运行该流程的已发布版本。
          </DialogDescription>
        </DialogHeader>

        <DialogBody className="space-y-4">
          <div className="flex items-center justify-between">
            <span className="text-xs text-muted-foreground">
              共 {triggers.length} 条事件监听规则
            </span>
            {isAdmin && (
              <Button size="xs" onClick={() => setShowCreate((v) => !v)}>
                <Plus className="h-3 w-3" />
                {showCreate ? "收起表单" : "新增事件触发器"}
              </Button>
            )}
          </div>

          {showCreate && (
            <div className="rounded-xl border border-primary/35 bg-primary/5 p-3.5 space-y-3 text-xs">
              <div className="space-y-1">
                <Label>触发器名称 *</Label>
                <Input
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="例如：员工签约转正自动入职流"
                  className="h-8 text-xs"
                />
              </div>
              <div className="grid grid-cols-2 gap-2.5">
                <div className="space-y-1">
                  <Label>监听事件类型</Label>
                  <SelectField
                    value={eventType}
                    onValueChange={(v) => setEventType(v as SubscribedEventType)}
                    className="h-8 text-xs"
                    options={EVENT_TYPES}
                  />
                </div>
                <div className="space-y-1">
                  <Label>限定对象类型（可选）</Label>
                  <SelectField
                    value={objectTypeCode}
                    onValueChange={setObjectTypeCode}
                    className="h-8 text-xs"
                    options={[
                      { value: "", label: "全部对象类型" },
                      ...objectTypes.map((ot) => ({
                        value: ot.code,
                        label: `${ot.name} (${ot.code})`,
                      })),
                    ]}
                  />
                </div>
              </div>
              <div className="space-y-1">
                <Label>过滤条件 filter_condition (JSON，可选)</Label>
                <Input
                  value={filterJson}
                  onChange={(e) => setFilterJson(e.target.value)}
                  placeholder='{"from_state": "signing", "to_state": "active"}'
                  className="h-8 text-xs font-mono"
                />
              </div>
              <div className="space-y-1">
                <Label>事件载荷 → 流程入参映射 input_mapping (JSON)</Label>
                <Textarea
                  value={mappingJson}
                  onChange={(e) => setMappingJson(e.target.value)}
                  className="font-mono text-[11px] min-h-[82px]"
                />
              </div>
              <div className="flex justify-end gap-2">
                <Button size="xs" variant="outline" onClick={() => setShowCreate(false)}>
                  取消
                </Button>
                <Button size="xs" onClick={handleCreate} disabled={saving}>
                  {saving ? "保存中..." : "创建触发器"}
                </Button>
              </div>
            </div>
          )}

          {loading ? (
            <div className="flex items-center justify-center py-10 gap-2 text-xs text-muted-foreground">
              <Loader2 className="h-4 w-4 animate-spin" />
              加载中...
            </div>
          ) : triggers.length === 0 ? (
            <div className="rounded-xl border border-dashed border-border py-10 text-center text-xs text-muted-foreground space-y-1.5">
              <BellRing className="h-6 w-6 mx-auto opacity-35" />
              <div>尚未配置本体事件触发器</div>
            </div>
          ) : (
            <div className="space-y-3">
              {triggers.map((t) => (
                <div
                  key={t.id}
                  className="rounded-xl border border-border bg-card p-3.5 space-y-2 text-xs"
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5 flex-wrap">
                      <span className="font-semibold">{t.name}</span>
                      <Badge variant="info" className="font-mono text-[10px]">
                        {t.event_type}
                      </Badge>
                      {t.object_type_id && (
                        <Badge variant="outline" className="text-[10px]">
                          {otNameById.get(t.object_type_id) || t.object_type_id.slice(0, 8)}
                        </Badge>
                      )}
                    </div>
                    {isAdmin && (
                      <div className="flex items-center gap-2">
                        <Switch
                          checked={t.enabled}
                          onCheckedChange={(v) => handleToggle(t, v)}
                        />
                        <Button
                          size="icon"
                          variant="ghost"
                          className="h-7 w-7 text-muted-foreground hover:text-destructive"
                          onClick={() => handleDelete(t)}
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </Button>
                      </div>
                    )}
                  </div>
                  {t.filter_condition && (
                    <div className="text-[11px] text-muted-foreground font-mono">
                      过滤：{JSON.stringify(t.filter_condition)}
                    </div>
                  )}
                  <pre className="rounded bg-muted/60 p-2 font-mono text-[10px] overflow-x-auto">
                    {JSON.stringify(t.input_mapping, null, 2)}
                  </pre>
                </div>
              ))}
            </div>
          )}
        </DialogBody>
      </DialogContent>
    </Dialog>
  );
}
