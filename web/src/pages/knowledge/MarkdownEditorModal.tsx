import { Loader2, Save } from "lucide-react";
import { useEffect, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { ApiError } from "@/api/client";
import { knowledgeApi } from "@/api/knowledge";
import { ontologyApi } from "@/api/ontology";
import { Button } from "@/components/ui/button";
import { Combobox, type ComboboxOption } from "@/components/ui/combobox";
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input, Label, Textarea } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { toast } from "@/stores/toastStore";
import {
  DOC_RELATION_LABELS,
  DOC_TYPE_LABELS,
  type DocLinkRelation,
  type DocType,
  type KnowledgeDocumentOut,
} from "@/types/knowledge";

interface MarkdownEditorModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  editingDoc?: KnowledgeDocumentOut | null;
  defaultObjectId?: string | null;
  defaultObjectLabel?: string | null;
  onSuccess: (doc: KnowledgeDocumentOut) => void;
}

const DEFAULT_TEMPLATE = `# 需求规格说明书（PRD）

## 1. 背景与目标

在此描述核心业务场景与验收标准...

## 2. 异常边界与约束

| 错误码 | 触发场景 | 预期处理策略 |
| --- | --- | --- |
| ERR_SAMPLE_400 | 关键字段缺失 | 拒绝请求并返回明确提示 |
`;

export function MarkdownEditorModal({
  open,
  onOpenChange,
  editingDoc = null,
  defaultObjectId = null,
  defaultObjectLabel = null,
  onSuccess,
}: MarkdownEditorModalProps) {
  const [title, setTitle] = useState("");
  const [docType, setDocType] = useState<DocType>("prd");
  const [tagsText, setTagsText] = useState("");
  const [content, setContent] = useState(DEFAULT_TEMPLATE);
  const [selectedObjectId, setSelectedObjectId] = useState<string>(defaultObjectId || "");
  const [relation, setRelation] = useState<DocLinkRelation>("primary");
  const [objectOptions, setObjectOptions] = useState<ComboboxOption[]>([]);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!open) return;
    if (editingDoc) {
      setTitle(editingDoc.title);
      setDocType(editingDoc.doc_type);
      setTagsText((editingDoc.tags || []).join(", "));
      setContent(editingDoc.raw_markdown || "");
      setSelectedObjectId("");
    } else {
      setTitle("");
      setDocType("prd");
      setTagsText("");
      setContent(DEFAULT_TEMPLATE);
      setSelectedObjectId(defaultObjectId || "");
      setRelation("primary");
    }

    if (!editingDoc && !defaultObjectId) {
      Promise.all([
        ontologyApi.listObjectTypes(),
        ontologyApi.listObjects({ page: 1, page_size: 100 }),
      ])
        .then(([types, objs]) => {
          const typeMap = new Map(types.map((t) => [t.id, t]));
          setObjectOptions(
            objs.items.map((o) => {
              const t = typeMap.get(o.object_type_id);
              return {
                value: o.id,
                label: o.title,
                badge: t ? t.name : undefined,
                subtitle: o.external_id || undefined,
              };
            })
          );
        })
        .catch(() => {});
    }
  }, [open, editingDoc, defaultObjectId]);

  const handleSave = async () => {
    if (!title.trim()) {
      toast.error("请输入文档标题");
      return;
    }
    if (!content.trim()) {
      toast.error("请输入 Markdown 正文内容");
      return;
    }
    const tags = tagsText
      .split(/[,，]/)
      .map((s) => s.trim())
      .filter(Boolean);

    setSaving(true);
    try {
      let doc: KnowledgeDocumentOut;
      if (editingDoc) {
        doc = await knowledgeApi.updateDocument(editingDoc.id, {
          title: title.trim(),
          doc_type: docType,
          tags,
          raw_markdown: content,
        });
        toast.success("文档已更新并重新入队向量化", doc.title);
      } else {
        doc = await knowledgeApi.createMarkdownDocument({
          title: title.trim(),
          content,
          doc_type: docType,
          tags,
          object_ids: selectedObjectId ? [selectedObjectId] : [],
          relation,
        });
        toast.success("Markdown 文档已创建并入队解析", doc.title);
      }
      onSuccess(doc);
      onOpenChange(false);
    } catch (err) {
      toast.error("保存失败", err instanceof ApiError ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent size="xl" className="max-w-5xl">
        <DialogHeader>
          <DialogTitle>
            {editingDoc ? `编辑 Markdown 文档：${editingDoc.title}` : "在线新建结构化 Markdown 文档"}
          </DialogTitle>
          <DialogDescription>
            支持标准 GFM 标题层级、表格与围栏代码块，保存后自动按阅读顺序切分章节面包屑并向量化。
          </DialogDescription>
        </DialogHeader>

        <DialogBody className="space-y-4">
          <div className="grid grid-cols-12 gap-3">
            <div className="col-span-5 space-y-1">
              <Label>文档标题 *</Label>
              <Input
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                placeholder="如：V2.6 结算风控引擎 PRD"
              />
            </div>
            <div className="col-span-3 space-y-1">
              <Label>分类</Label>
              <SelectField
                value={docType}
                onValueChange={(v) => setDocType(v as DocType)}
                options={(Object.keys(DOC_TYPE_LABELS) as DocType[]).map((k) => ({
                  value: k,
                  label: DOC_TYPE_LABELS[k],
                }))}
              />
            </div>
            <div className="col-span-4 space-y-1">
              <Label>标签（逗号分隔）</Label>
              <Input
                value={tagsText}
                onChange={(e) => setTagsText(e.target.value)}
                placeholder="PRD, 核心链路"
              />
            </div>
          </div>

          {!editingDoc && (
            <div className="grid grid-cols-12 gap-3 rounded-lg border border-border bg-muted/15 p-2.5">
              <div className="col-span-8 space-y-1">
                <Label>挂载本体对象（可选）</Label>
                {defaultObjectId ? (
                  <Input
                    value={defaultObjectLabel || defaultObjectId}
                    disabled
                    className="h-8 text-xs"
                  />
                ) : (
                  <Combobox
                    value={selectedObjectId}
                    onValueChange={setSelectedObjectId}
                    options={objectOptions}
                    clearable
                    placeholder="不挂载（归属租户知识库）"
                    searchPlaceholder="搜索产品 / 版本 / 需求..."
                  />
                )}
              </div>
              <div className="col-span-4 space-y-1">
                <Label>挂载关系</Label>
                <SelectField
                  value={relation}
                  onValueChange={(v) => setRelation(v as DocLinkRelation)}
                  options={(Object.keys(DOC_RELATION_LABELS) as DocLinkRelation[]).map(
                    (k) => ({ value: k, label: DOC_RELATION_LABELS[k] })
                  )}
                />
              </div>
            </div>
          )}

          {/* 左右分栏编辑 + 实时渲染预览 */}
          <div className="grid grid-cols-2 gap-3">
            <div className="space-y-1">
              <Label>Markdown 原文 *</Label>
              <Textarea
                value={content}
                onChange={(e) => setContent(e.target.value)}
                className="min-h-[360px] max-h-[440px] font-mono text-xs leading-relaxed resize-none"
                placeholder="输入结构化 Markdown..."
              />
            </div>
            <div className="space-y-1 flex flex-col">
              <Label>实时渲染预览</Label>
              <div className="flex-1 min-h-[360px] max-h-[440px] overflow-y-auto rounded-lg border border-border bg-card p-4">
                <div className="markdown-body text-xs">
                  <ReactMarkdown remarkPlugins={[remarkGfm]}>{content}</ReactMarkdown>
                </div>
              </div>
            </div>
          </div>
        </DialogBody>

        <DialogFooter>
          <Button variant="outline" size="sm" onClick={() => onOpenChange(false)}>
            取消
          </Button>
          <Button size="sm" onClick={handleSave} disabled={saving}>
            {saving ? (
              <>
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                保存并入队...
              </>
            ) : (
              <>
                <Save className="h-3.5 w-3.5" />
                {editingDoc ? "保存并重新解析" : "创建并解析"}
              </>
            )}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
