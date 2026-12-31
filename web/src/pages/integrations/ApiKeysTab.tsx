import {
  Ban,
  Check,
  Copy,
  KeyRound,
  Plus,
  ShieldAlert,
  ShieldCheck,
} from "lucide-react";
import { useState } from "react";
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
import { Input, Label } from "@/components/ui/input";
import { cn, formatDateTime } from "@/lib/utils";
import { confirm } from "@/stores/confirmStore";
import { toast } from "@/stores/toastStore";
import type { ApiKeyCreatedOut, ApiKeyOut, ApiKeyScope } from "@/types/integration";

const SCOPE_OPTIONS: { value: ApiKeyScope; label: string; desc: string }[] = [
  { value: "ontology:read", label: "ontology:read", desc: "MCP / 外部只读查询元模型、实体、多跳图谱与聚合统计（适合业务 App BFF 只读消费）" },
  { value: "knowledge:read", label: "knowledge:read", desc: "MCP / 外部双路混合检索企业知识库文档 (RAG)" },
  { value: "knowledge:write", label: "knowledge:write", desc: "MCP 新建/更新 Markdown 知识文档并挂载本体对象" },
  { value: "media:write", label: "media:write", desc: "允许调用 /api/media/upload 上传图片等视觉媒体资产" },
  { value: "action:execute", label: "action:execute", desc: "MCP 执行免审批的受控写回 Action（如草稿态资产/思路沉淀）" },
  { value: "action:execute_approved", label: "action:execute_approved", desc: "允许 MCP 执行需审批的高危 Action（谨慎授予）" },
  { value: "webhook:invoke", label: "webhook:invoke", desc: "允许调用入站 Webhook 同步本体" },
  { value: "ontology:write", label: "ontology:write", desc: "允许直接写入/更新本体实例" },
  { value: "*", label: "* (全权限)", desc: "拥有当前租户外部集成与 MCP 全部权限" },
];

interface ApiKeysTabProps {
  items: ApiKeyOut[];
  isAdmin: boolean;
  onRefresh: () => Promise<void>;
  onRawKeyCreated: (rawKey: string) => void;
}

export function ApiKeysTab({
  items,
  isAdmin,
  onRefresh,
  onRawKeyCreated,
}: ApiKeysTabProps) {
  const [createOpen, setCreateOpen] = useState(false);
  const [name, setName] = useState("");
  const [scopes, setScopes] = useState<ApiKeyScope[]>(["webhook:invoke"]);
  const [expiresDays, setExpiresDays] = useState("90");
  const [creating, setCreating] = useState(false);

  // 新签发的一次性明文密钥展示弹窗
  const [createdKey, setCreatedKey] = useState<ApiKeyCreatedOut | null>(null);
  const [copied, setCopied] = useState(false);

  if (!isAdmin) {
    return (
      <Card>
        <EmptyState
          icon={<ShieldAlert className="h-6 w-6" />}
          title="仅租户管理员可管理 API Key"
          description="请使用租户管理员账号（如演示账号 demo_admin）登录以签发或吊销外部系统接入密钥。"
        />
      </Card>
    );
  }

  const toggleScope = (sc: ApiKeyScope) => {
    setScopes((prev) =>
      prev.includes(sc) ? prev.filter((s) => s !== sc) : [...prev, sc]
    );
  };

  const handleCreate = async () => {
    if (!name.trim()) {
      toast.error("请填写密钥备注名称");
      return;
    }
    if (scopes.length === 0) {
      toast.error("请至少选择一个授权范围 (scopes)");
      return;
    }
    const daysNum = expiresDays.trim() ? parseInt(expiresDays, 10) : null;
    if (daysNum !== null && (Number.isNaN(daysNum) || daysNum < 1 || daysNum > 3650)) {
      toast.error("有效天数需在 1 ~ 3650 之间，或留空表示永不过期");
      return;
    }

    setCreating(true);
    try {
      const res = await integrationApi.createApiKey({
        name: name.trim(),
        scopes,
        expires_in_days: daysNum,
      });
      setCreateOpen(false);
      setName("");
      setCreatedKey(res);
      setCopied(false);
      onRawKeyCreated(res.raw_key);
      toast.success("API Key 签发成功", "已自动暂存至「模拟推送测试器」方便立即调试");
      await onRefresh();
    } catch (err) {
      toast.error("签发失败", err instanceof ApiError ? err.message : String(err));
    } finally {
      setCreating(false);
    }
  };

  const handleRevoke = async (k: ApiKeyOut) => {
    const ok = await confirm({
      title: `吊销 API Key「${k.name}」`,
      description: `吊销前缀为 ${k.key_prefix}... 的密钥后将立即失效，依赖该密钥的外部 Webhook 将无法再写入本体，且不可恢复。`,
      confirmText: "确认吊销",
      variant: "destructive",
    });
    if (!ok) return;
    try {
      await integrationApi.revokeApiKey(k.id);
      toast.success("已吊销 API Key", k.name);
      await onRefresh();
    } catch (err) {
      toast.error("吊销失败", err instanceof ApiError ? err.message : String(err));
    }
  };

  const copyRawKey = async () => {
    if (!createdKey) return;
    await navigator.clipboard.writeText(createdKey.raw_key);
    setCopied(true);
    toast.success("已复制到剪贴板");
  };

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between gap-3 flex-wrap">
        <div>
          <h2 className="text-sm font-semibold">租户 API Key 管理</h2>
          <p className="text-xs text-muted-foreground mt-0.5">
            供外部 ERP / HR / CRM 系统携带 <code className="font-mono">X-API-Key</code>{" "}
            调用入站 Webhook，数据库仅存 SHA-256 哈希（共 {items.length} 把）
          </p>
        </div>
        <Button size="sm" onClick={() => setCreateOpen(true)}>
          <Plus className="h-3.5 w-3.5" />
          签发新 API Key
        </Button>
      </div>

      {items.length === 0 ? (
        <Card>
          <EmptyState
            icon={<KeyRound className="h-6 w-6" />}
            title="尚未签发 API Key"
            description="点击右上角签发一把带 webhook:invoke 权限的密钥，即可在「Webhook 触发器」里体验在线模拟推送。"
          />
        </Card>
      ) : (
        <Card className="overflow-hidden">
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead>
                <tr className="border-b border-border bg-muted/40 text-left text-muted-foreground">
                  <th className="px-4 py-2.5 font-medium">密钥名称</th>
                  <th className="px-4 py-2.5 font-medium">前缀标识</th>
                  <th className="px-4 py-2.5 font-medium">授权范围 (Scopes)</th>
                  <th className="px-4 py-2.5 font-medium">状态</th>
                  <th className="px-4 py-2.5 font-medium">过期时间</th>
                  <th className="px-4 py-2.5 font-medium">最近使用</th>
                  <th className="px-4 py-2.5 font-medium text-right">操作</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border/60">
                {items.map((k) => (
                  <tr key={k.id} className="hover:bg-muted/25 transition-colors">
                    <td className="px-4 py-3 font-medium text-foreground">{k.name}</td>
                    <td className="px-4 py-3 font-mono text-muted-foreground">
                      {k.key_prefix}••••••••
                    </td>
                    <td className="px-4 py-3">
                      <div className="flex flex-wrap gap-1">
                        {k.scopes.map((sc) => (
                          <Badge key={sc} variant="outline" className="font-mono text-[10px]">
                            {sc}
                          </Badge>
                        ))}
                      </div>
                    </td>
                    <td className="px-4 py-3">
                      <Badge variant={k.status === "active" ? "success" : "destructive"}>
                        {k.status === "active" ? "生效中" : "已吊销"}
                      </Badge>
                    </td>
                    <td className="px-4 py-3 font-mono text-[11px] text-muted-foreground">
                      {k.expires_at ? formatDateTime(k.expires_at) : "永不过期"}
                    </td>
                    <td className="px-4 py-3 font-mono text-[11px] text-muted-foreground">
                      {formatDateTime(k.last_used_at)}
                    </td>
                    <td className="px-4 py-3 text-right">
                      {k.status === "active" ? (
                        <Button
                          size="xs"
                          variant="outline"
                          className="text-destructive hover:bg-destructive/10"
                          onClick={() => handleRevoke(k)}
                        >
                          <Ban className="h-3 w-3" />
                          吊销
                        </Button>
                      ) : (
                        <span className="text-muted-foreground">—</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}

      {/* 签发弹窗 */}
      <Dialog open={createOpen} onOpenChange={setCreateOpen}>
        <DialogContent size="md">
          <DialogHeader>
            <DialogTitle>签发租户 API Key</DialogTitle>
            <DialogDescription>
              明文密钥仅在创建成功时展示一次，请及时保存并配置到外部业务系统。
            </DialogDescription>
          </DialogHeader>
          <DialogBody className="space-y-4">
            <div className="space-y-1.5">
              <Label>密钥名称 *</Label>
              <Input
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="例如：门店 ERP 房源同步密钥"
              />
            </div>

            <div className="space-y-2">
              <div className="flex items-center justify-between gap-2">
                <Label>授权范围 (scopes) *</Label>
                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    onClick={() =>
                      setScopes([
                        "ontology:read",
                        "knowledge:read",
                        "knowledge:write",
                        "media:write",
                        "action:execute",
                      ])
                    }
                    className="rounded border border-primary/40 bg-primary/10 px-2 py-0.5 text-[10px] font-medium text-primary hover:bg-primary/20 transition-colors"
                  >
                    一键选 MCP 创作权限
                  </button>
                  <button
                    type="button"
                    onClick={() => setScopes(["ontology:read"])}
                    className="rounded border border-border bg-muted/50 px-2 py-0.5 text-[10px] text-muted-foreground hover:text-foreground transition-colors"
                  >
                    仅 App/MCP 只读
                  </button>
                </div>
              </div>
              <div className="space-y-1.5">
                {SCOPE_OPTIONS.map((opt) => {
                  const active = scopes.includes(opt.value);
                  return (
                    <button
                      key={opt.value}
                      type="button"
                      onClick={() => toggleScope(opt.value)}
                      className={cn(
                        "w-full flex items-center justify-between rounded-lg border px-3 py-2 text-left text-xs transition-colors",
                        active
                          ? "border-primary bg-primary/10 text-foreground"
                          : "border-border bg-card text-muted-foreground hover:border-primary/40"
                      )}
                    >
                      <div>
                        <div className="font-mono font-medium">{opt.label}</div>
                        <div className="text-[11px] text-muted-foreground mt-0.5">
                          {opt.desc}
                        </div>
                      </div>
                      {active && <ShieldCheck className="h-4 w-4 text-primary shrink-0" />}
                    </button>
                  );
                })}
              </div>
            </div>

            <div className="space-y-1.5">
              <Label>有效天数（1 ~ 3650，留空表示永不过期）</Label>
              <Input
                type="number"
                value={expiresDays}
                onChange={(e) => setExpiresDays(e.target.value)}
                placeholder="例如：90"
              />
            </div>
          </DialogBody>
          <DialogFooter>
            <Button variant="outline" size="sm" onClick={() => setCreateOpen(false)}>
              取消
            </Button>
            <Button size="sm" onClick={handleCreate} disabled={creating}>
              {creating ? "签发中..." : "立即签发"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* 一次性明文密钥展示弹窗 */}
      <Dialog open={Boolean(createdKey)} onOpenChange={(o) => !o && setCreatedKey(null)}>
        <DialogContent size="md">
          <DialogHeader>
            <DialogTitle>API Key 签发成功（仅展示一次）</DialogTitle>
            <DialogDescription>
              关闭此窗口后后端将无法再次还原明文密钥，请立即复制妥善保存。
            </DialogDescription>
          </DialogHeader>
          {createdKey && (
            <DialogBody className="space-y-3">
              <div className="rounded-xl border border-emerald-500/40 bg-emerald-500/8 p-3.5 space-y-2">
                <div className="text-[11px] text-muted-foreground">
                  密钥名称：{createdKey.name}
                </div>
                <div className="flex items-center gap-2">
                  <code className="flex-1 rounded bg-card border border-border px-3 py-2 font-mono text-xs break-all select-all">
                    {createdKey.raw_key}
                  </code>
                  <Button size="sm" onClick={copyRawKey}>
                    {copied ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
                    {copied ? "已复制" : "复制"}
                  </Button>
                </div>
              </div>
              <p className="text-[11px] text-muted-foreground">
                提示：系统已将本次签发的密钥临时填入「Webhook 在线模拟推送测试器」；若用于跨项目 AI Agent 接入本体 MCP，可直接复制下方 Streamable HTTP 配置：
              </p>
              <pre className="rounded-lg border border-border bg-muted/40 p-2.5 font-mono text-[10px] overflow-x-auto select-all leading-relaxed">
{JSON.stringify(
  {
    mcpServers: {
      ontology: {
        url: `${window.location.origin.replace(":5173", ":8080")}/mcp`,
        headers: {
          "X-API-Key": createdKey.raw_key,
        },
      },
    },
  },
  null,
  2
)}
              </pre>
            </DialogBody>
          )}
          <DialogFooter>
            <Button size="sm" onClick={() => setCreatedKey(null)}>
              我已保存，关闭
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
