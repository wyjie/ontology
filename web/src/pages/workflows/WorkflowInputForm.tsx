import { Code2, SlidersHorizontal, Sparkles } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { ontologyApi } from "@/api/ontology";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Combobox } from "@/components/ui/combobox";
import { Input, Label, Textarea } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import type { ObjectOut, ObjectTypeOut } from "@/types/ontology";
import type { WorkflowGraph } from "@/types/workflow";

export interface StartInputFieldDef {
  name: string;
  label: string;
  type: "string" | "int" | "float" | "bool" | "enum" | "json" | "object_ref";
  required?: boolean;
  default?: unknown;
  description?: string;
  enum_values?: string[];
  object_type_code?: string;
}

/**
 * 提取流程输入字段定义：
 * 1. 优先读取 start 节点显式配置的 config.input_fields
 * 2. 若未配置，则自动扫描整个画布中的 {{input.xxx}} 占位符并智能推断中文名、类型与本体对象选择器
 */
export function resolveWorkflowInputFields(
  graph: WorkflowGraph | null | undefined,
  objectTypes: ObjectTypeOut[]
): StartInputFieldDef[] {
  const nodes = graph?.nodes || [];
  const startNode = nodes.find((n) => n.type === "start");
  const explicit = startNode?.config?.input_fields;
  if (Array.isArray(explicit) && explicit.length > 0) {
    return explicit as StartInputFieldDef[];
  }

  // 回退：自动扫描画布中出现的 {{input.xxx}}
  const raw = JSON.stringify(graph || {});
  const regex = /\{\{\s*input\.([a-zA-Z0-9_]+)\s*\}\}/g;
  const found: string[] = [];
  const seen = new Set<string>();
  let m: RegExpExecArray | null;
  while ((m = regex.exec(raw)) !== null) {
    if (!seen.has(m[1])) {
      seen.add(m[1]);
      found.push(m[1]);
    }
  }

  const otCodes = new Set(objectTypes.map((o) => o.code));
  const otNameMap = new Map(objectTypes.map((o) => [o.code, o.name]));

  if (found.length === 0) {
    return [
      {
        name: "question",
        label: "输入内容",
        type: "string",
        required: true,
        default: "帮我查询总价在 200 万以内、幸福花园的三居室房源",
      },
    ];
  }

  return found.map((key): StartInputFieldDef => {
    // 智能识别 xxx_id -> 本体对象下拉选择器（如 house_id -> house）
    if (key.endsWith("_id")) {
      const prefix = key.slice(0, -3);
      if (otCodes.has(prefix)) {
        return {
          name: key,
          label: `目标${otNameMap.get(prefix) || prefix}`,
          type: "object_ref",
          object_type_code: prefix,
          required: true,
          description: `从当前租户的「${otNameMap.get(prefix)}」实例中选择`,
        };
      }
    }
    if (key === "question" || key === "query") {
      return {
        name: key,
        label: "自然语言问题",
        type: "string",
        required: true,
        default: "帮我查询总价在 200 万以内、幸福花园的三居室房源",
      };
    }
    if (key.includes("price")) {
      return {
        name: key,
        label: key === "new_price" ? "新挂牌总价 (万元)" : "价格",
        type: "float",
        required: true,
        default: 188,
      };
    }
    if (key === "reason") {
      return {
        name: key,
        label: "业务原因 / 备注",
        type: "string",
        required: true,
        default: "业主置换急售让利调整挂牌价",
      };
    }
    return {
      name: key,
      label: key,
      type: "string",
      required: false,
      default: "",
    };
  });
}

interface WorkflowInputFormProps {
  graph: WorkflowGraph | null | undefined;
  objectTypes: ObjectTypeOut[];
  disabled?: boolean;
  onChange: (payload: Record<string, unknown>, error: string | null) => void;
}

export function WorkflowInputForm({
  graph,
  objectTypes,
  disabled = false,
  onChange,
}: WorkflowInputFormProps) {
  const fields = useMemo(
    () => resolveWorkflowInputFields(graph, objectTypes),
    [graph, objectTypes]
  );

  const [mode, setMode] = useState<"form" | "json">("form");
  const [rawValues, setRawValues] = useState<Record<string, unknown>>({});
  const [jsonText, setJsonText] = useState("{}");
  const [objectOptions, setObjectOptions] = useState<Record<string, ObjectOut[]>>({});

  // 为所有 object_ref 字段自动拉取真实本体实例列表供下拉选择
  const refTypeCodes = useMemo(
    () =>
      Array.from(
        new Set(
          fields
            .filter((f) => f.type === "object_ref" && f.object_type_code)
            .map((f) => f.object_type_code!)
        )
      ),
    [fields]
  );

  useEffect(() => {
    let active = true;
    refTypeCodes.forEach(async (code) => {
      try {
        const res = await ontologyApi.listObjects({
          object_type_code: code,
          page: 1,
          page_size: 80,
        });
        if (active) {
          setObjectOptions((prev) => ({ ...prev, [code]: res.items }));
        }
      } catch {
        // 静默回退允许手填 UUID
      }
    });
    return () => {
      active = false;
    };
  }, [refTypeCodes]);

  // 初始化默认值（以及在加载出 object_ref 列表后自动预选第一条实例方便开箱即跑）
  useEffect(() => {
    const init: Record<string, unknown> = {};
    fields.forEach((f) => {
      if (f.default !== undefined && f.default !== null) {
        init[f.name] =
          f.type === "json" && typeof f.default === "object"
            ? JSON.stringify(f.default, null, 2)
            : f.default;
      } else if (f.type === "bool") {
        init[f.name] = false;
      } else if (f.type === "object_ref" && f.object_type_code) {
        init[f.name] = objectOptions[f.object_type_code]?.[0]?.id || "";
      } else {
        init[f.name] = "";
      }
    });
    setRawValues(init);
    setJsonText(JSON.stringify(init, null, 2));
  }, [fields]);

  // 当 objectOptions 异步加载完成且对应字段为空时，自动预选第一个实例
  useEffect(() => {
    setRawValues((prev) => {
      let changed = false;
      const next = { ...prev };
      for (const f of fields) {
        if (f.type === "object_ref" && f.object_type_code && !next[f.name]) {
          const first = objectOptions[f.object_type_code]?.[0];
          if (first) {
            next[f.name] = first.id;
            changed = true;
          }
        }
      }
      return changed ? next : prev;
    });
  }, [objectOptions, fields]);

  // 实时计算输出 JSON 与校验错误
  useEffect(() => {
    if (mode === "json") {
      try {
        const parsed = JSON.parse(jsonText);
        if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
          onChange({}, "启动参数必须是 JSON 对象");
        } else {
          onChange(parsed, null);
        }
      } catch (err) {
        onChange({}, err instanceof Error ? err.message : "JSON 语法错误");
      }
      return;
    }

    const out: Record<string, unknown> = {};
    let errMsg: string | null = null;

    for (const f of fields) {
      const raw = rawValues[f.name];
      if (f.type === "bool") {
        out[f.name] = Boolean(raw);
        continue;
      }
      const empty =
        raw === undefined ||
        raw === null ||
        (typeof raw === "string" && raw.trim() === "");

      if (empty) {
        if (f.required) {
          errMsg = errMsg || `请填写必填参数「${f.label}」`;
        }
        continue;
      }

      if (f.type === "int") {
        const n = Number(raw);
        if (!Number.isInteger(n)) errMsg = errMsg || `「${f.label}」必须为整数`;
        else out[f.name] = n;
      } else if (f.type === "float") {
        const n = Number(raw);
        if (Number.isNaN(n)) errMsg = errMsg || `「${f.label}」必须为有效数值`;
        else out[f.name] = n;
      } else if (f.type === "json") {
        try {
          out[f.name] = typeof raw === "string" ? JSON.parse(raw) : raw;
        } catch {
          errMsg = errMsg || `「${f.label}」不是合法 JSON`;
        }
      } else {
        out[f.name] = String(raw);
      }
    }

    onChange(out, errMsg);
  }, [mode, rawValues, jsonText, fields, onChange]);

  const switchMode = () => {
    if (mode === "form") {
      // 同步当前表单值到 JSON 框
      const preview: Record<string, unknown> = {};
      for (const f of fields) {
        const v = rawValues[f.name];
        if (f.type === "int" || f.type === "float") {
          preview[f.name] = v === "" ? null : Number(v);
        } else if (f.type === "bool") {
          preview[f.name] = Boolean(v);
        } else {
          preview[f.name] = v;
        }
      }
      setJsonText(JSON.stringify(preview, null, 2));
      setMode("json");
    } else {
      try {
        const parsed = JSON.parse(jsonText);
        if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
          setRawValues(parsed);
        }
      } catch {
        // ignore invalid json when switching back
      }
      setMode("form");
    }
  };

  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-1.5 text-xs font-medium text-foreground">
          <Sparkles className="h-3.5 w-3.5 text-primary" />
          <span>启动参数 ({mode === "form" ? "智能表单" : "JSON 模式"})</span>
        </div>
        <Button
          type="button"
          size="xs"
          variant="outline"
          onClick={switchMode}
          disabled={disabled}
        >
          {mode === "form" ? (
            <>
              <Code2 className="h-3 w-3" />
              切换 JSON
            </>
          ) : (
            <>
              <SlidersHorizontal className="h-3 w-3" />
              切换表单
            </>
          )}
        </Button>
      </div>

      {mode === "json" ? (
        <Textarea
          value={jsonText}
          onChange={(e) => setJsonText(e.target.value)}
          disabled={disabled}
          className="font-mono text-xs min-h-[180px] leading-relaxed"
        />
      ) : (
        <div className="space-y-3">
          {fields.map((f) => {
            const candidates = f.object_type_code
              ? objectOptions[f.object_type_code] || []
              : [];

            return (
              <div key={f.name} className="space-y-1.5">
                <div className="flex items-center justify-between gap-2">
                  <Label className="flex items-center gap-1">
                    <span>{f.label}</span>
                    {f.required && <span className="text-rose-500">*</span>}
                  </Label>
                  <Badge variant="secondary" className="font-mono text-[10px]">
                    {f.name}
                  </Badge>
                </div>

                {f.type === "bool" ? (
                  <div className="flex items-center gap-2 pt-0.5">
                    <Switch
                      disabled={disabled}
                      checked={Boolean(rawValues[f.name])}
                      onCheckedChange={(v) =>
                        setRawValues((prev) => ({ ...prev, [f.name]: v }))
                      }
                    />
                    <span className="text-xs text-muted-foreground">
                      {rawValues[f.name] ? "是 (true)" : "否 (false)"}
                    </span>
                  </div>
                ) : f.type === "enum" ? (
                  <SelectField
                    disabled={disabled}
                    value={String(rawValues[f.name] ?? "")}
                    onValueChange={(v) =>
                      setRawValues((prev) => ({ ...prev, [f.name]: v }))
                    }
                    placeholder="请选择"
                    className="h-9 text-xs"
                    options={[
                      { value: "", label: "-- 请选择 --" },
                      ...(f.enum_values || []).map((opt) => ({
                        value: opt,
                        label: opt,
                      })),
                    ]}
                  />
                ) : f.type === "object_ref" && candidates.length > 0 ? (
                  <Combobox
                    disabled={disabled}
                    value={String(rawValues[f.name] ?? "")}
                    onValueChange={(v) =>
                      setRawValues((prev) => ({ ...prev, [f.name]: v }))
                    }
                    placeholder="搜索并选择本体实例..."
                    searchPlaceholder="按名称、状态或外部编码搜索..."
                    options={candidates.map((obj) => ({
                      value: obj.id,
                      label: obj.title,
                      subtitle: obj.external_id || obj.id.slice(0, 12),
                      badge: obj.state || undefined,
                    }))}
                  />
                ) : f.type === "int" || f.type === "float" ? (
                  <Input
                    disabled={disabled}
                    type="number"
                    step={f.type === "int" ? "1" : "any"}
                    value={String(rawValues[f.name] ?? "")}
                    onChange={(e) =>
                      setRawValues((prev) => ({ ...prev, [f.name]: e.target.value }))
                    }
                    placeholder={f.description || `请输入 ${f.label}`}
                    className="h-9 text-xs"
                  />
                ) : f.type === "json" ? (
                  <Textarea
                    disabled={disabled}
                    value={String(rawValues[f.name] ?? "")}
                    onChange={(e) =>
                      setRawValues((prev) => ({ ...prev, [f.name]: e.target.value }))
                    }
                    className="font-mono text-xs min-h-[84px]"
                  />
                ) : f.name === "question" || f.name === "query" || f.name.includes("summary") ? (
                  <Textarea
                    disabled={disabled}
                    value={String(rawValues[f.name] ?? "")}
                    onChange={(e) =>
                      setRawValues((prev) => ({ ...prev, [f.name]: e.target.value }))
                    }
                    placeholder={f.description || `请输入 ${f.label}`}
                    className="text-xs min-h-[76px]"
                  />
                ) : (
                  <Input
                    disabled={disabled}
                    value={String(rawValues[f.name] ?? "")}
                    onChange={(e) =>
                      setRawValues((prev) => ({ ...prev, [f.name]: e.target.value }))
                    }
                    placeholder={f.description || `请输入 ${f.label}`}
                    className="h-9 text-xs"
                  />
                )}

                {f.description && (
                  <p className="text-[11px] text-muted-foreground">{f.description}</p>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
