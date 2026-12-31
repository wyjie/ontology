import { KeyRound, RefreshCw, ScrollText, Webhook } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { ApiError } from "@/api/client";
import { integrationApi } from "@/api/integration";
import { ontologyApi } from "@/api/ontology";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useAuthStore } from "@/stores/authStore";
import { toast } from "@/stores/toastStore";
import type { ApiKeyOut, WebhookTriggerOut } from "@/types/integration";
import type { LinkTypeOut, ObjectTypeOut } from "@/types/ontology";
import { ApiKeysTab } from "./ApiKeysTab";
import { WebhookDeliveriesTab } from "./WebhookDeliveriesTab";
import { WebhookTriggersTab } from "./WebhookTriggersTab";

export function IntegrationsPage() {
  const { user } = useAuthStore();
  const isAdmin = user?.role === "admin";

  const [tab, setTab] = useState("webhooks");
  const [loading, setLoading] = useState(true);
  const [apiKeys, setApiKeys] = useState<ApiKeyOut[]>([]);
  const [triggers, setTriggers] = useState<WebhookTriggerOut[]>([]);
  const [objectTypes, setObjectTypes] = useState<ObjectTypeOut[]>([]);
  const [linkTypes, setLinkTypes] = useState<LinkTypeOut[]>([]);
  const [latestRawKey, setLatestRawKey] = useState("");
  const [deliveryRefreshToken, setDeliveryRefreshToken] = useState(0);

  const loadAll = useCallback(async () => {
    setLoading(true);
    try {
      const [whs, ots, lts] = await Promise.all([
        integrationApi.listWebhookTriggers(),
        ontologyApi.listObjectTypes("active"),
        ontologyApi.listLinkTypes("active"),
      ]);
      setTriggers(whs);
      setObjectTypes(ots);
      setLinkTypes(lts);
      if (isAdmin) {
        const keys = await integrationApi.listApiKeys();
        setApiKeys(keys);
      }
    } catch (err) {
      toast.error(
        "加载外部集成配置失败",
        err instanceof ApiError ? err.message : String(err)
      );
    } finally {
      setLoading(false);
    }
  }, [isAdmin]);

  useEffect(() => {
    loadAll();
  }, [loadAll]);

  return (
    <Tabs
      value={tab}
      onValueChange={setTab}
      className="flex h-full flex-col overflow-hidden"
    >
      <div className="flex items-center justify-between gap-3 border-b border-border bg-card/50 px-5 py-2.5 shrink-0">
        <TabsList>
          <TabsTrigger value="webhooks">
            <Webhook className="h-3.5 w-3.5" />
            Webhook 触发器 ({triggers.length})
          </TabsTrigger>
          <TabsTrigger value="keys">
            <KeyRound className="h-3.5 w-3.5" />
            API Key 管理 ({apiKeys.length})
          </TabsTrigger>
          <TabsTrigger value="deliveries">
            <ScrollText className="h-3.5 w-3.5" />
            调用日志排查
          </TabsTrigger>
        </TabsList>

        <Button variant="outline" size="sm" onClick={loadAll} disabled={loading}>
          <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
          刷新
        </Button>
      </div>

      <TabsContent value="webhooks" className="flex-1 overflow-y-auto p-5">
        <WebhookTriggersTab
          items={triggers}
          objectTypes={objectTypes}
          linkTypes={linkTypes}
          isAdmin={isAdmin}
          defaultApiKey={latestRawKey}
          onRefresh={loadAll}
          onDeliveryCreated={async () => setDeliveryRefreshToken((n) => n + 1)}
        />
      </TabsContent>

      <TabsContent value="keys" className="flex-1 overflow-y-auto p-5">
        <ApiKeysTab
          items={apiKeys}
          isAdmin={isAdmin}
          onRefresh={loadAll}
          onRawKeyCreated={(raw) => setLatestRawKey(raw)}
        />
      </TabsContent>

      <TabsContent value="deliveries" className="flex-1 overflow-y-auto p-5">
        <WebhookDeliveriesTab
          triggers={triggers}
          refreshToken={deliveryRefreshToken}
        />
      </TabsContent>
    </Tabs>
  );
}
