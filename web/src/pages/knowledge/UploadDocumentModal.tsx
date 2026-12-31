import { FileText, Loader2, Upload } from "lucide-react";
import { useEffect, useRef, useState } from "react";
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
import { Input, Label } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { cn } from "@/lib/utils";
import { toast } from "@/stores/toastStore";
import {
  DOC_RELATION_LABELS,
  DOC_TYPE_LABELS,
  type DocLinkRelation,
  type DocType,
  type KnowledgeDocumentOut,
} from "@/types/knowledge";

interface UploadDocumentModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  defaultObjectId?: string | null;
  defaultObjectLabel?: string | null;
  onSuccess: (doc: KnowledgeDocumentOut) => void;
}

const ACCEPTED_EXTS = ".md,.markdown,.txt,.docx,.pdf";

export function UploadDocumentModal({
  open,
  onOpenChange,
  defaultObjectId = null,
  defaultObjectLabel = null,
  onSuccess,
}: UploadDocumentModalProps) {
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [dragging, setDragging] = useState(false);
  const [title, setTitle] = useState("");
  const [docType, setDocType] = useState<DocType>("prd");
  const [tagsText, setTagsText] = useState("");
  const [selectedObjectId, setSelectedObjectId] = useState<string>(defaultObjectId || "");
  const [relation, setRelation] = useState<DocLinkRelation>("primary");
  const [chunkSize, setChunkSize] = useState("800");
  const [chunkOverlap, setChunkOverlap] = useState("120");
  const [objectOptions, setObjectOptions] = useState<ComboboxOption[]>([]);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (!open) return;
    setFile(null);
    setTitle("");
    setDocType("prd");
    setTagsText("");
    setSelectedObjectId(defaultObjectId || "");
    setRelation("primary");
    setChunkSize("800");
    setChunkOverlap("120");

    if (!defaultObjectId) {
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
  }, [open, defaultObjectId]);

  const handleSelectFile = (f: File | null) => {
    if (!f) return;
    setFile(f);
    if (!title.trim()) {
      const base = f.name.replace(/\.[^.]+$/, "");
      setTitle(base);
    }
  };

  const handleSubmit = async () => {
    if (!file) {
      toast.error("请先选择要上传的文档");
      return;
    }
    const cs = Number(chunkSize) || 800;
    const co = Number(chunkOverlap) || 120;
    if (co >= cs) {
      toast.error("分片重叠字数必须小于分片大小");
      return;
    }
    setSubmitting(true);
    try {
      const tags = tagsText
        .split(/[,，]/)
        .map((s) => s.trim())
        .filter(Boolean);
      const doc = await knowledgeApi.uploadDocument({
        file,
        title: title.trim() || undefined,
        doc_type: docType,
        tags,
        object_ids: selectedObjectId ? [selectedObjectId] : [],
        relation,
        chunk_size: cs,
        chunk_overlap: co,
      });
      toast.success("文档已上传并入队解析", doc.title);
      onSuccess(doc);
      onOpenChange(false);
    } catch (err) {
      toast.error("文档上传失败", err instanceof ApiError ? err.message : String(err));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent size="md">
        <DialogHeader>
          <DialogTitle>上传知识文档</DialogTitle>
          <DialogDescription>
            支持 MD / TXT（内置阅读顺序解析，开箱即用）；配置外部文档解析服务后额外支持 DOCX / PDF（最大 30MB）。
          </DialogDescription>
        </DialogHeader>

        <DialogBody className="space-y-4">
          {/* 拖拽上传区 */}
          <div
            onClick={() => fileInputRef.current?.click()}
            onDragOver={(e) => {
              e.preventDefault();
              setDragging(true);
            }}
            onDragLeave={() => setDragging(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDragging(false);
              const dropped = e.dataTransfer.files?.[0];
              if (dropped) handleSelectFile(dropped);
            }}
            className={cn(
              "flex flex-col items-center justify-center rounded-xl border-2 border-dashed px-4 py-6 text-center cursor-pointer transition-colors",
              dragging
                ? "border-primary bg-primary/5"
                : "border-border bg-muted/20 hover:border-primary/50 hover:bg-muted/35"
            )}
          >
            <input
              ref={fileInputRef}
              type="file"
              accept={ACCEPTED_EXTS}
              className="hidden"
              onChange={(e) => handleSelectFile(e.target.files?.[0] || null)}
            />
            {file ? (
              <div className="flex items-center gap-2.5 text-xs">
                <FileText className="h-5 w-5 text-primary shrink-0" />
                <div className="text-left">
                  <div className="font-medium text-foreground">{file.name}</div>
                  <div className="text-[11px] text-muted-foreground">
                    {(file.size / 1024).toFixed(1)} KB · 点击或拖拽替换文件
                  </div>
                </div>
              </div>
            ) : (
              <>
                <Upload className="h-6 w-6 text-muted-foreground mb-2" />
                <div className="text-xs font-medium">拖拽文件到此处，或点击选择文件</div>
                <div className="text-[11px] text-muted-foreground mt-1">
                  支持 .md / .txt / .docx / .pdf
                </div>
              </>
            )}
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div className="space-y-1.5">
              <Label>文档标题</Label>
              <Input
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                placeholder="默认取文件名"
              />
            </div>
            <div className="space-y-1.5">
              <Label>文档分类</Label>
              <SelectField
                value={docType}
                onValueChange={(v) => setDocType(v as DocType)}
                options={(Object.keys(DOC_TYPE_LABELS) as DocType[]).map((k) => ({
                  value: k,
                  label: DOC_TYPE_LABELS[k],
                }))}
              />
            </div>
          </div>

          <div className="space-y-1.5">
            <Label>标签（逗号分隔，可选）</Label>
            <Input
              value={tagsText}
              onChange={(e) => setTagsText(e.target.value)}
              placeholder="如：V2.5, 退款, 幂等"
            />
          </div>

          {/* 挂载本体对象 */}
          <div className="grid grid-cols-12 gap-3 rounded-lg border border-border bg-muted/15 p-3">
            <div className="col-span-8 space-y-1.5">
              <Label>挂载到本体对象（可选）</Label>
              {defaultObjectId ? (
                <Input
                  value={defaultObjectLabel || defaultObjectId}
                  disabled
                  className="text-xs"
                />
              ) : (
                <Combobox
                  value={selectedObjectId}
                  onValueChange={setSelectedObjectId}
                  options={objectOptions}
                  clearable
                  placeholder="不挂载（归属租户公共知识库）"
                  searchPlaceholder="搜索产品 / 版本 / 需求..."
                />
              )}
            </div>
            <div className="col-span-4 space-y-1.5">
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

          {/* 分片参数 */}
          <div className="grid grid-cols-2 gap-3">
            <div className="space-y-1.5">
              <Label>分片大小 (chunk_size)</Label>
              <Input
                type="number"
                min={200}
                max={4000}
                value={chunkSize}
                onChange={(e) => setChunkSize(e.target.value)}
                className="font-mono text-xs"
              />
            </div>
            <div className="space-y-1.5">
              <Label>重叠窗口 (chunk_overlap)</Label>
              <Input
                type="number"
                min={0}
                max={800}
                value={chunkOverlap}
                onChange={(e) => setChunkOverlap(e.target.value)}
                className="font-mono text-xs"
              />
            </div>
          </div>
        </DialogBody>

        <DialogFooter>
          <Button variant="outline" size="sm" onClick={() => onOpenChange(false)}>
            取消
          </Button>
          <Button size="sm" onClick={handleSubmit} disabled={submitting || !file}>
            {submitting ? (
              <>
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                上传入队中...
              </>
            ) : (
              <>
                <Upload className="h-3.5 w-3.5" />
                上传并解析
              </>
            )}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
