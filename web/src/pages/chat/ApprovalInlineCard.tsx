import {
  CheckCircle2,
  Code2,
  Loader2,
  ShieldAlert,
  SlidersHorizontal,
  Sparkles,
  XCircle,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { ontologyApi } from "@/api/ontology";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Combobox, type ComboboxOption } from "@/components/ui/combobox";
import { Input, Label, Textarea } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { toast } from "@/stores/toastStore";
import type { PendingApprovalPayload } from "@/types/chat";
import type { ObjectOut, PropertyDefinition } from "@/types/ontology";

interface ApprovalInlineCardProps {
  approval: PendingApprovalPayload;
  resolved?: {
    decision: "approve" | "reject";
    comment?: string;
    editedParams?: Record<string, unknown> | null;
  } | null;
  submitting?: boolean;
  onSubmit: (
    decision: "approve" | "reject",
    editedParams: Record<string, unknown> | null,
    comment: string
  ) => void;
}

function formatObjectSubtitle(obj: ObjectOut): string {
  const props = obj.properties || {};
  const parts: string[] = [];
  for (const [k, v] of Object.entries(props)) {
    if (v === null || v === undefined || v === "" || v === obj.title || k === "status") {
      continue;
    }
    if (Array.isArray(v)) {
      if (v.length > 0) parts.push(v.slice(0, 3).join("/"));
    } else if (typeof v !== "object") {
      parts.push(String(v));
    }
    if (parts.length >= 2) break;
  }
  return parts.join(" · ") || obj.external_id || obj.id.slice(0, 12);
}

/**
 * Schema 驱动的 Human-in-the-Loop 审批卡片（100% 零硬编码）：
 * - 自动读取 ActionType.input_schema（若历史挂起载荷未携带，自动按 action_code 回源拉取）
 * - 声明了 ref_object_type_code 的参数自动渲染可搜索本体对象 Combobox，默认选中 AI 推荐实体并标明「AI 推荐」，审批人可直接搜索改选
 * - enum 自动渲染下拉、bool 自动渲染开关、长文本/对象数组自动渲染多行编辑器
 */
export function ApprovalInlineCard({
  approval,
  resolved,
  submitting = false,
  onSubmit,
}: ApprovalInlineCardProps) {
  const initialParams = useMemo(
    () => approval.params || approval.payload || {},
    [approval.params, approval.payload]
  );

  const [resolvedSchema, setResolvedSchema] = useState<PropertyDefinition[]>(
    () => approval.input_schema || []
  );
  const [refObjectsMap, setRefObjectsMap] = useState<Record<string, ObjectOut[]>>({});

  const [editMode, setEditMode] = useState<"fields" | "json">("fields");
  const [fieldDrafts, setFieldDrafts] = useState<Record<string, unknown>>(() => {
    const map: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(initialParams)) {
      map[k] =
        typeof v === "object" && v !== null
          ? JSON.stringify(v, null, 2)
          : typeof v === "boolean"
            ? v
            : String(v ?? "");
    }
    return map;
  });
  const [jsonDraft, setJsonDraft] = useState(() =>
    JSON.stringify(initialParams, null, 2)
  );
  const [comment, setComment] = useState("");

  // 若旧挂起记录没带 input_schema 但有 action_code，自动按元模型拉取一次
  useEffect(() => {
    if (approval.input_schema && approval.input_schema.length > 0) {
      setResolvedSchema(approval.input_schema);
      return;
    }
    if (!approval.action_code) return;
    let cancelled = false;
    ontologyApi
      .listActionTypes("active")
      .then((list) => {
        if (cancelled) return;
        const found = list.find((a) => a.code === approval.action_code);
        if (found?.input_schema?.length) {
          setResolvedSchema(found.input_schema);
        }
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [approval.input_schema, approval.action_code]);

  // 批量加载所有 ref_object_type_code 对应的候选本体实例
  const refTypeCodes = useMemo(
    () =>
      Array.from(
        new Set(
          resolvedSchema
            .map((p) => p.ref_object_type_code?.trim())
            .filter((c): c is string => Boolean(c))
        )
      ),
    [resolvedSchema]
  );

  useEffect(() => {
    if (refTypeCodes.length === 0) return;
    let cancelled = false;
    Promise.all(
      refTypeCodes.map(async (code) => {
        try {
          const res = await ontologyApi.listObjects({
            object_type_code: code,
            page: 1,
            page_size: 100,
          });
          return [code, res.items] as const;
        } catch {
          return [code, [] as ObjectOut[]] as const;
        }
      })
    ).then((entries) => {
      if (cancelled) return;
      const next: Record<string, ObjectOut[]> = {};
      for (const [code, items] of entries) {
        next[code] = items;
      }
      setRefObjectsMap(next);
    });
    return () => {
      cancelled = true;
    };
  }, [refTypeCodes]);

  const schemaMap = useMemo(
    () => new Map(resolvedSchema.map((p) => [p.name, p])),
    [resolvedSchema]
  );

  // 合并展示字段顺序：优先按 input_schema 定义顺序，再追加额外动态键
  const orderedFieldKeys = useMemo(() => {
    const keys: string[] = [];
    const seen = new Set<string>();
    for (const p of resolvedSchema) {
      keys.push(p.name);
      seen.add(p.name);
    }
    for (const k of Object.keys(fieldDrafts)) {
      if (!seen.has(k)) {
        keys.push(k);
        seen.add(k);
      }
    }
    return keys;
  }, [resolvedSchema, fieldDrafts]);

  const title =
    approval.action_name || approval.title || approval.node_name || "待人工审批操作";

  const updateFieldValue = (key: string, val: unknown) => {
    const next = { ...fieldDrafts, [key]: val };
    setFieldDrafts(next);
    // 同步尝试更新 JSON 视图
    const previewObj: Record<string, unknown> = {};
    for (const [k, raw] of Object.entries(next)) {
      const prop = schemaMap.get(k);
      const orig = initialParams[k];
      if (prop?.type === "bool" || typeof orig === "boolean") {
        previewObj[k] = Boolean(raw);
      } else if (
        prop?.type === "array" ||
        prop?.type === "json" ||
        (typeof orig === "object" && orig !== null)
      ) {
        try {
          previewObj[k] = typeof raw === "string" ? JSON.parse(raw) : raw;
        } catch {
          previewObj[k] = raw;
        }
      } else if (prop?.type === "int" || prop?.type === "float" || typeof orig === "number") {
        const n = Number(raw);
        previewObj[k] = raw === "" || Number.isNaN(n) ? raw : n;
      } else {
        previewObj[k] = raw;
      }
    }
    setJsonDraft(JSON.stringify(previewObj, null, 2));
  };

  const parseEditedParams = (): Record<string, unknown> | null => {
    if (editMode === "json") {
      try {
        const parsed = JSON.parse(jsonDraft);
        if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
          throw new Error("参数必须是 JSON 对象");
        }
        return parsed;
      } catch (err) {
        toast.error(
          "参数 JSON 格式无效",
          err instanceof Error ? err.message : String(err)
        );
        return null;
      }
    }

    const out: Record<string, unknown> = {};
    for (const k of orderedFieldKeys) {
      const raw = fieldDrafts[k];
      const prop = schemaMap.get(k);
      const orig = initialParams[k];

      if (prop?.type === "bool" || typeof orig === "boolean") {
        out[k] = Boolean(raw);
        continue;
      }

      const rawStr = typeof raw === "string" ? raw : String(raw ?? "");
      if (rawStr.trim() === "") {
        if (prop?.required) {
          toast.error(`必填参数「${prop.label} (${k})」不能为空`);
          return null;
        }
        continue;
      }

      if (prop?.type === "int") {
        const n = Number(rawStr);
        if (!Number.isInteger(n)) {
          toast.error(`参数「${prop.label}」必须是整数`);
          return null;
        }
        out[k] = n;
      } else if (prop?.type === "float" || typeof orig === "number") {
        const n = Number(rawStr);
        if (Number.isNaN(n)) {
          toast.error(`参数「${prop?.label || k}」必须是有效数值`);
          return null;
        }
        out[k] = n;
      } else if (
        prop?.type === "array" ||
        prop?.type === "json" ||
        (typeof orig === "object" && orig !== null)
      ) {
        try {
          out[k] = JSON.parse(rawStr);
        } catch {
          toast.error(`参数「${prop?.label || k}」必须是合法 JSON`);
          return null;
        }
      } else {
        out[k] = rawStr;
      }
    }
    return out;
  };

  const handleDecision = (decision: "approve" | "reject") => {
    if (decision === "approve") {
      const parsed = parseEditedParams();
      if (parsed === null) return;
      onSubmit("approve", parsed, comment.trim());
    } else {
      onSubmit("reject", null, comment.trim() || "审批人拒绝执行");
    }
  };

  const resolveObjectLabel = (refCode: string, objId: string): string | null => {
    const list = refObjectsMap[refCode] || [];
    const found = list.find((o) => o.id === objId);
    return found ? found.title : null;
  };

  if (resolved) {
    const approved = resolved.decision === "approve";
    return (
      <div
        className={`rounded-xl border p-3.5 text-xs space-y-2 ${
          approved
            ? "border-emerald-500/35 bg-emerald-500/5"
            : "border-rose-500/35 bg-rose-500/5"
        }`}
      >
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-1.5 font-semibold">
            {approved ? (
              <CheckCircle2 className="h-4 w-4 text-emerald-500" />
            ) : (
              <XCircle className="h-4 w-4 text-rose-500" />
            )}
            <span>{title}</span>
          </div>
          <Badge variant={approved ? "success" : "destructive"}>
            {approved ? "已批准执行" : "已拒绝"}
          </Badge>
        </div>
        {resolved.comment && (
          <div className="text-muted-foreground">审批意见：{resolved.comment}</div>
        )}
        {resolved.editedParams && (
          <pre className="rounded bg-muted/60 p-2 font-mono text-[11px] overflow-x-auto max-h-48">
            {JSON.stringify(resolved.editedParams, null, 2)}
          </pre>
        )}
      </div>
    );
  }

  return (
    <div className="rounded-xl border-2 border-amber-500/50 bg-amber-500/[0.06] p-4 space-y-3 shadow-sm">
      <div className="flex items-start justify-between gap-2">
        <div className="space-y-0.5">
          <div className="flex items-center gap-2 flex-wrap">
            <ShieldAlert className="h-4 w-4 text-amber-500 shrink-0" />
            <span className="text-xs font-semibold text-foreground">{title}</span>
            {approval.action_code && (
              <Badge variant="outline" className="font-mono text-[10px]">
                {approval.action_code}
              </Badge>
            )}
            <Badge variant="warning">等待人工审批</Badge>
          </div>
          {approval.description && (
            <p className="text-[11px] text-muted-foreground">{approval.description}</p>
          )}
        </div>

        <Button
          type="button"
          variant="ghost"
          size="xs"
          onClick={() => setEditMode((m) => (m === "fields" ? "json" : "fields"))}
          className="shrink-0"
        >
          {editMode === "fields" ? (
            <>
              <Code2 className="h-3 w-3" />
              JSON 编辑
            </>
          ) : (
            <>
              <SlidersHorizontal className="h-3 w-3" />
              表单编辑
            </>
          )}
        </Button>
      </div>

      {/* Schema 驱动的可修改参数区 */}
      <div className="rounded-lg border border-border bg-card p-3 space-y-3">
        <div className="flex items-center justify-between gap-2">
          <span className="text-[11px] font-medium text-muted-foreground">
            AI 提议的执行参数（审批前可直接下拉改选或微调覆盖）：
          </span>
        </div>

        {editMode === "fields" ? (
          orderedFieldKeys.length === 0 ? (
            <div className="text-xs text-muted-foreground">无参数</div>
          ) : (
            <div className="space-y-2.5">
              {orderedFieldKeys.map((k) => {
                const prop = schemaMap.get(k);
                const rawVal = fieldDrafts[k];
                const strVal = typeof rawVal === "string" ? rawVal : String(rawVal ?? "");
                const origRaw = initialParams[k];
                const origStr =
                  origRaw !== undefined && origRaw !== null && typeof origRaw !== "object"
                    ? String(origRaw)
                    : "";
                const refCode = prop?.ref_object_type_code?.trim();
                const isComplex =
                  prop?.type === "array" ||
                  prop?.type === "json" ||
                  (typeof origRaw === "object" && origRaw !== null);
                const isLongText = !refCode && !isComplex && strVal.length > 60;

                // 为 ref_object_type_code 构建带「AI 推荐」标记的下拉选项（AI 推荐置顶）
                let refComboOptions: ComboboxOption[] = [];
                if (refCode) {
                  const objs = refObjectsMap[refCode] || [];
                  refComboOptions = objs
                    .map((o) => {
                      const isAiPick = Boolean(origStr && o.id === origStr);
                      return {
                        value: o.id,
                        label: o.title,
                        subtitle: formatObjectSubtitle(o),
                        badge: isAiPick ? "AI 推荐" : o.state || undefined,
                        _priority: isAiPick ? 0 : 1,
                      };
                    })
                    .sort((a, b) => a._priority - b._priority)
                    .map(({ _priority: _p, ...rest }) => rest);
                }

                const changedFromAi =
                  Boolean(refCode && origStr && strVal && strVal !== origStr);
                const aiOrigLabel =
                  refCode && origStr ? resolveObjectLabel(refCode, origStr) : null;

                return (
                  <div key={k} className="grid grid-cols-12 items-start gap-2">
                    <div className="col-span-4 pt-1.5 min-w-0">
                      <Label className="text-[11px] flex items-center gap-1 flex-wrap">
                        <span className="font-medium text-foreground truncate">
                          {prop?.label || k}
                        </span>
                        {prop?.required && <span className="text-rose-500">*</span>}
                      </Label>
                      <div className="font-mono text-[10px] text-muted-foreground truncate">
                        {k}
                        {refCode ? ` → ${refCode}` : ""}
                      </div>
                    </div>

                    <div className="col-span-8 space-y-1">
                      {refCode ? (
                        <>
                          <Combobox
                            value={strVal}
                            onValueChange={(v) => updateFieldValue(k, v)}
                            options={refComboOptions}
                            clearable={!prop?.required}
                            placeholder={`搜索并选择 ${prop?.label || refCode}...`}
                            searchPlaceholder={`按姓名/名称或属性搜索 ${refCode}...`}
                            className="h-8 text-xs"
                          />
                          {origStr && strVal === origStr && (
                            <div className="inline-flex items-center gap-1 text-[10px] text-primary">
                              <Sparkles className="h-2.5 w-2.5" />
                              当前为模型基于本体关系自动推荐，点下拉可改派其他人选
                            </div>
                          )}
                          {changedFromAi && (
                            <div className="text-[10px] text-amber-600 dark:text-amber-400">
                              审批人已改派（原 AI 推荐：{aiOrigLabel || origStr.slice(0, 8)}）
                            </div>
                          )}
                        </>
                      ) : prop?.type === "enum" && prop.enum_values?.length ? (
                        <SelectField
                          className="h-8 text-xs"
                          value={strVal}
                          onValueChange={(v) => updateFieldValue(k, v)}
                          options={prop.enum_values.map((opt) => ({
                            value: opt,
                            label: opt === origStr ? `${opt} (AI 推荐)` : opt,
                          }))}
                        />
                      ) : prop?.type === "bool" || typeof origRaw === "boolean" ? (
                        <div className="flex items-center gap-2 pt-1">
                          <Switch
                            checked={Boolean(rawVal)}
                            onCheckedChange={(v) => updateFieldValue(k, v)}
                          />
                          <span className="text-xs text-muted-foreground">
                            {rawVal ? "是 (true)" : "否 (false)"}
                          </span>
                        </div>
                      ) : isComplex ? (
                        <Textarea
                          className="min-h-[110px] font-mono text-[11px] leading-relaxed"
                          value={strVal}
                          onChange={(e) => updateFieldValue(k, e.target.value)}
                        />
                      ) : isLongText ? (
                        <Textarea
                          className="min-h-[68px] text-xs"
                          value={strVal}
                          onChange={(e) => updateFieldValue(k, e.target.value)}
                        />
                      ) : (
                        <Input
                          className="h-8 text-xs"
                          value={strVal}
                          onChange={(e) => updateFieldValue(k, e.target.value)}
                        />
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          )
        ) : (
          <Textarea
            value={jsonDraft}
            onChange={(e) => setJsonDraft(e.target.value)}
            className="font-mono text-xs min-h-[140px]"
          />
        )}
      </div>

      {/* 审批意见 + 决议按钮 */}
      <div className="flex flex-col sm:flex-row items-stretch sm:items-center gap-2">
        <Input
          value={comment}
          onChange={(e) => setComment(e.target.value)}
          placeholder="填写审批意见或拒绝理由（可选）..."
          className="h-8 text-xs flex-1 bg-card"
          disabled={submitting}
        />
        <div className="flex items-center gap-2 shrink-0">
          <Button
            type="button"
            variant="outline"
            size="sm"
            className="border-rose-500/40 text-rose-600 dark:text-rose-400 hover:bg-rose-500/10"
            onClick={() => handleDecision("reject")}
            disabled={submitting}
          >
            <XCircle className="h-3.5 w-3.5" />
            拒绝
          </Button>
          <Button
            type="button"
            size="sm"
            className="bg-emerald-600 hover:bg-emerald-700 text-white"
            onClick={() => handleDecision("approve")}
            disabled={submitting}
          >
            {submitting ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <CheckCircle2 className="h-3.5 w-3.5" />
            )}
            批准执行
          </Button>
        </div>
      </div>
    </div>
  );
}
