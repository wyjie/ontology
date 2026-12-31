import { AlertCircle, AlertTriangle, ImagePlus, Loader2 } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { ApiError } from "@/api/client";
import { mediaApi, type MediaUploadOut } from "@/api/media";
import { ontologyApi } from "@/api/ontology";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Combobox, type ComboboxOption } from "@/components/ui/combobox";
import { Input, Label, Textarea } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import {
  CHECKERBOARD_BG_STYLE,
  isImagePropertyName,
  isImageUrlValue,
} from "@/lib/media";
import { toast } from "@/stores/toastStore";
import type { ObjectOut, PropertyDefinition, StateConfig } from "@/types/ontology";

interface DynamicPropertyFormProps {
  schema: PropertyDefinition[];
  stateConfig?: StateConfig | null;
  initialValues?: Record<string, unknown>;
  currentState?: string | null;
  isEdit?: boolean;
  onChange: (values: Record<string, unknown>, validationError: string | null) => void;
}

function buildObjectSubtitle(obj: ObjectOut): string {
  const props = obj.properties || {};
  const parts: string[] = [];
  for (const [k, v] of Object.entries(props)) {
    if (v === null || v === undefined || v === "" || v === obj.title) continue;
    if (k === "status") continue;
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
 * 根据 ObjectType.properties_schema / LinkType.properties_schema / ActionType.input_schema 动态生成类型安全的表单：
 * - 支持全部 9 种后端字段类型：string / int / float / bool / date / datetime / enum / array / json
 * - 支持 ref_object_type_code：自动拉取对应类型本体实例并渲染可搜索 Combobox 对象选择器（零硬编码）
 */
export function DynamicPropertyForm({
  schema,
  stateConfig,
  initialValues,
  currentState,
  isEdit = false,
  onChange,
}: DynamicPropertyFormProps) {
  const [rawValues, setRawValues] = useState<Record<string, unknown>>({});
  const [refOptionsMap, setRefOptionsMap] = useState<Record<string, ComboboxOption[]>>({});
  const [uploadingField, setUploadingField] = useState<string | null>(null);
  const [uploadMetaMap, setUploadMetaMap] = useState<Record<string, MediaUploadOut>>({});
  const fileInputRefs = useRef<Record<string, HTMLInputElement | null>>({});

  const hasImageMetaField = useMemo(
    () => schema.some((p) => p.name === "image_meta" && p.type === "json"),
    [schema]
  );

  const handleImageUpload = async (fieldName: string, file: File) => {
    setUploadingField(fieldName);
    try {
      const res = await mediaApi.upload(file, {
        checkSquare: true,
        checkAlpha: true,
      });
      setUploadMetaMap((prev) => ({ ...prev, [fieldName]: res }));
      setRawValues((prev) => {
        const next: Record<string, unknown> = {
          ...prev,
          [fieldName]: res.url,
        };
        if (hasImageMetaField) {
          next.image_meta = JSON.stringify(
            {
              width: res.width,
              height: res.height,
              format: res.format,
              aspect_ratio: res.aspect_ratio,
              has_alpha: res.has_alpha,
              has_alpha_channel: res.has_alpha_channel,
              file_size_bytes: res.file_size_bytes,
              sha256: res.sha256,
              warnings: res.warnings,
            },
            null,
            2
          );
        }
        return next;
      });
      if (res.warnings.length > 0) {
        toast.info("图片已上传（有格式提示）", res.warnings.join("；"));
      } else {
        toast.success(
          "图片上传成功",
          `${res.width}×${res.height} ${res.format.toUpperCase()}${res.has_alpha ? " · 透明底" : ""}`
        );
      }
    } catch (err) {
      toast.error("图片上传失败", err instanceof ApiError ? err.message : String(err));
    } finally {
      setUploadingField(null);
    }
  };

  const refTypeCodes = useMemo(
    () =>
      Array.from(
        new Set(
          schema
            .map((p) => p.ref_object_type_code?.trim())
            .filter((c): c is string => Boolean(c))
        )
      ),
    [schema]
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
          const opts: ComboboxOption[] = res.items.map((o) => ({
            value: o.id,
            label: o.title,
            subtitle: buildObjectSubtitle(o),
            badge: o.state || undefined,
          }));
          return [code, opts] as const;
        } catch {
          return [code, [] as ComboboxOption[]] as const;
        }
      })
    ).then((entries) => {
      if (cancelled) return;
      const next: Record<string, ComboboxOption[]> = {};
      for (const [code, opts] of entries) {
        next[code] = opts;
      }
      setRefOptionsMap(next);
    });
    return () => {
      cancelled = true;
    };
  }, [refTypeCodes]);

  useEffect(() => {
    const init: Record<string, unknown> = {};
    for (const prop of schema) {
      const val = initialValues?.[prop.name];
      if (val !== undefined && val !== null) {
        if (prop.type === "array" && Array.isArray(val)) {
          const hasObjects = val.some((item) => typeof item === "object" && item !== null);
          init[prop.name] = hasObjects ? JSON.stringify(val, null, 2) : val.join(", ");
        } else if (prop.type === "json" && typeof val === "object") {
          init[prop.name] = JSON.stringify(val, null, 2);
        } else {
          init[prop.name] = val;
        }
      } else if (!isEdit && prop.default !== undefined && prop.default !== null) {
        if (prop.type === "array" && Array.isArray(prop.default)) {
          init[prop.name] = prop.default.join(", ");
        } else {
          init[prop.name] = prop.default;
        }
      } else if (
        !isEdit &&
        stateConfig &&
        stateConfig.field === prop.name &&
        stateConfig.initial
      ) {
        init[prop.name] = stateConfig.initial;
      } else if (prop.type === "bool") {
        init[prop.name] = false;
      } else {
        init[prop.name] = "";
      }
    }
    setRawValues(init);
  }, [schema, initialValues, isEdit, stateConfig]);

  useEffect(() => {
    const cleaned: Record<string, unknown> = {};
    let errMsg: string | null = null;

    for (const prop of schema) {
      const raw = rawValues[prop.name];

      if (prop.type === "bool") {
        cleaned[prop.name] = Boolean(raw);
        continue;
      }

      const isEmpty =
        raw === undefined ||
        raw === null ||
        (typeof raw === "string" && raw.trim() === "");

      if (isEmpty) {
        if (prop.required && !isEdit) {
          errMsg = errMsg || `请填写必填字段「${prop.label} (${prop.name})」`;
        }
        continue;
      }

      if (prop.type === "int") {
        const num = Number(raw);
        if (!Number.isInteger(num)) {
          errMsg = errMsg || `字段「${prop.label}」必须是整数`;
        } else {
          cleaned[prop.name] = num;
        }
      } else if (prop.type === "float") {
        const num = Number(raw);
        if (Number.isNaN(num)) {
          errMsg = errMsg || `字段「${prop.label}」必须是有效数值`;
        } else {
          cleaned[prop.name] = num;
        }
      } else if (prop.type === "array") {
        const str = String(raw).trim();
        if (str.startsWith("[")) {
          try {
            const parsed = JSON.parse(str);
            if (!Array.isArray(parsed)) {
              errMsg = errMsg || `字段「${prop.label}」必须是合法数组`;
            } else {
              cleaned[prop.name] = parsed;
            }
          } catch {
            errMsg = errMsg || `字段「${prop.label}」JSON 数组格式无效`;
          }
        } else {
          const items = str
            .split(/[,，\n]/)
            .map((s) => s.trim())
            .filter(Boolean);
          cleaned[prop.name] = items;
        }
      } else if (prop.type === "json") {
        if (typeof raw === "string") {
          try {
            cleaned[prop.name] = JSON.parse(raw);
          } catch {
            errMsg = errMsg || `字段「${prop.label}」不是合法的 JSON`;
          }
        } else {
          cleaned[prop.name] = raw;
        }
      } else {
        cleaned[prop.name] = String(raw);
      }
    }

    onChange(cleaned, errMsg);
  }, [rawValues, schema, isEdit, onChange]);

  const setField = (name: string, val: unknown) => {
    setRawValues((prev) => ({ ...prev, [name]: val }));
  };

  if (schema.length === 0) {
    return (
      <div className="rounded-lg border border-dashed border-border p-4 text-center text-xs text-muted-foreground">
        该类型尚未定义属性字段（properties_schema 为空）
      </div>
    );
  }

  return (
    <div className="space-y-3.5">
      {schema.map((prop) => {
        const isStateField = stateConfig?.field === prop.name;
        const allowedNextStates =
          isEdit && isStateField && currentState && stateConfig
            ? stateConfig.transitions[currentState] || []
            : null;
        const refCode = prop.ref_object_type_code?.trim();

        return (
          <div key={prop.name} className="space-y-1.5">
            <div className="flex items-center justify-between gap-2">
              <Label className="flex items-center gap-1.5">
                <span>{prop.label}</span>
                <span className="font-mono text-[10px] text-muted-foreground font-normal">
                  {prop.name}
                </span>
                {prop.required && <span className="text-rose-500">*</span>}
              </Label>
              <div className="flex items-center gap-1">
                {refCode && (
                  <Badge variant="info" className="font-mono text-[10px]">
                    ref: {refCode}
                  </Badge>
                )}
                {isStateField && (
                  <Badge variant="info" className="text-[10px]">
                    状态机 ({stateConfig?.mode})
                  </Badge>
                )}
                <Badge variant="secondary" className="font-mono text-[10px]">
                  {prop.type}
                </Badge>
              </div>
            </div>

            {refCode ? (
              <Combobox
                value={String(rawValues[prop.name] ?? "")}
                onValueChange={(v) => setField(prop.name, v)}
                options={refOptionsMap[refCode] || []}
                clearable={!prop.required}
                placeholder={`搜索并选择 ${prop.label} (${refCode})...`}
                searchPlaceholder={`按名称或属性搜索 ${refCode}...`}
              />
            ) : prop.type === "bool" ? (
              <div className="flex items-center gap-2 pt-0.5">
                <Switch
                  checked={Boolean(rawValues[prop.name])}
                  onCheckedChange={(checked) => setField(prop.name, checked)}
                />
                <span className="text-xs text-muted-foreground">
                  {rawValues[prop.name] ? "是 (true)" : "否 (false)"}
                </span>
              </div>
            ) : prop.type === "enum" ? (
              <div className="space-y-1">
                <SelectField
                  value={String(rawValues[prop.name] ?? "")}
                  onValueChange={(v) => setField(prop.name, v)}
                  placeholder="请选择"
                  options={[
                    { value: "", label: "-- 请选择 --" },
                    ...(prop.enum_values || []).map((opt) => {
                      const blocked = Boolean(
                        allowedNextStates &&
                          stateConfig?.mode === "strict" &&
                          opt !== currentState &&
                          !allowedNextStates.includes(opt)
                      );
                      return {
                        value: opt,
                        label: `${opt}${opt === currentState ? " (当前)" : ""}${blocked ? " (不可直接流转)" : ""}`,
                        disabled: blocked,
                      };
                    }),
                  ]}
                />
                {allowedNextStates && (
                  <p className="flex items-center gap-1 text-[11px] text-muted-foreground">
                    <AlertCircle className="h-3 w-3 shrink-0" />
                    当前状态 <code className="font-mono">{currentState}</code> 可流转至：
                    {allowedNextStates.length > 0
                      ? allowedNextStates.join(" / ")
                      : "终态（无后续流转）"}
                  </p>
                )}
              </div>
            ) : prop.type === "int" || prop.type === "float" ? (
              <Input
                type="number"
                step={prop.type === "int" ? "1" : "any"}
                value={String(rawValues[prop.name] ?? "")}
                onChange={(e) => setField(prop.name, e.target.value)}
                placeholder={prop.description || `请输入 ${prop.label}`}
              />
            ) : prop.type === "date" ? (
              <Input
                type="date"
                value={String(rawValues[prop.name] ?? "")}
                onChange={(e) => setField(prop.name, e.target.value)}
              />
            ) : prop.type === "datetime" ? (
              <Input
                type="text"
                value={String(rawValues[prop.name] ?? "")}
                onChange={(e) => setField(prop.name, e.target.value)}
                placeholder="ISO 时间，如 2026-11-23T12:00:00+08:00"
              />
            ) : prop.type === "array" ? (
              <Textarea
                className="min-h-[60px] text-xs font-mono"
                value={String(rawValues[prop.name] ?? "")}
                onChange={(e) => setField(prop.name, e.target.value)}
                placeholder="字符串列表可用逗号分隔；对象数组请填写合法 JSON 数组 [...]"
              />
            ) : prop.type === "json" ? (
              <Textarea
                className="font-mono text-xs"
                value={String(rawValues[prop.name] ?? "")}
                onChange={(e) => setField(prop.name, e.target.value)}
                placeholder='输入合法 JSON，例如 {"key": "value"}'
              />
            ) : prop.type === "string" && isImagePropertyName(prop.name) ? (
              <div className="space-y-2">
                <div className="flex items-center gap-2">
                  <Input
                    type="text"
                    className="flex-1 font-mono text-xs"
                    value={String(rawValues[prop.name] ?? "")}
                    onChange={(e) => setField(prop.name, e.target.value)}
                    placeholder={prop.description || "粘贴图片 URL 或点击右侧上传图片"}
                  />
                  <input
                    ref={(el) => {
                      fileInputRefs.current[prop.name] = el;
                    }}
                    type="file"
                    accept="image/png,image/webp,image/jpeg"
                    className="hidden"
                    onChange={(e) => {
                      const f = e.target.files?.[0];
                      if (f) {
                        void handleImageUpload(prop.name, f);
                      }
                      e.target.value = "";
                    }}
                  />
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    disabled={uploadingField === prop.name}
                    onClick={() => fileInputRefs.current[prop.name]?.click()}
                  >
                    {uploadingField === prop.name ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <ImagePlus className="h-3.5 w-3.5" />
                    )}
                    {uploadingField === prop.name ? "上传中..." : "上传图片"}
                  </Button>
                </div>

                {isImageUrlValue(rawValues[prop.name]) && (
                  <div className="flex items-start gap-3 rounded-lg border border-border bg-muted/20 p-2.5">
                    <div
                      className="h-20 w-20 shrink-0 rounded-md border border-border overflow-hidden flex items-center justify-center p-1"
                      style={CHECKERBOARD_BG_STYLE}
                    >
                      <img
                        src={String(rawValues[prop.name])}
                        alt={prop.label}
                        className="max-h-full max-w-full object-contain"
                      />
                    </div>
                    <div className="min-w-0 flex-1 space-y-1.5 text-[11px]">
                      <div className="flex flex-wrap items-center gap-1.5">
                        {uploadMetaMap[prop.name] && (
                          <>
                            <Badge variant="secondary" className="font-mono text-[10px]">
                              {uploadMetaMap[prop.name].width}×{uploadMetaMap[prop.name].height}
                            </Badge>
                            <Badge variant="outline" className="font-mono text-[10px]">
                              {uploadMetaMap[prop.name].format.toUpperCase()}
                            </Badge>
                            <Badge
                              variant={
                                uploadMetaMap[prop.name].has_alpha ? "success" : "warning"
                              }
                              className="text-[10px]"
                            >
                              {uploadMetaMap[prop.name].has_alpha ? "透明底 ✓" : "非透明底"}
                            </Badge>
                          </>
                        )}
                      </div>
                      {uploadMetaMap[prop.name]?.warnings?.length > 0 && (
                        <div className="flex items-start gap-1 text-amber-600 dark:text-amber-400">
                          <AlertTriangle className="h-3.5 w-3.5 shrink-0 mt-0.5" />
                          <span>{uploadMetaMap[prop.name].warnings.join("；")}</span>
                        </div>
                      )}
                      <div className="font-mono text-[10px] text-muted-foreground truncate">
                        {String(rawValues[prop.name])}
                      </div>
                    </div>
                  </div>
                )}
              </div>
            ) : (
              <Input
                type="text"
                value={String(rawValues[prop.name] ?? "")}
                onChange={(e) => setField(prop.name, e.target.value)}
                placeholder={prop.description || `请输入 ${prop.label}`}
              />
            )}

            {prop.description && !isStateField && (
              <p className="text-[11px] text-muted-foreground">{prop.description}</p>
            )}
          </div>
        );
      })}
    </div>
  );
}
