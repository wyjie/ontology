import type { PageData } from "@/types/api";
import type {
  ApiKeyCreate,
  ApiKeyCreatedOut,
  ApiKeyOut,
  DeliveryStatus,
  WebhookDeliveryOut,
  WebhookInvokeOut,
  WebhookTriggerCreate,
  WebhookTriggerOut,
  WebhookTriggerUpdate,
} from "@/types/integration";
import { apiRequest, buildQueryString } from "./client";

export const integrationApi = {
  // ---------------- API Keys ----------------
  listApiKeys() {
    return apiRequest<ApiKeyOut[]>("/api/api-keys");
  },
  createApiKey(body: ApiKeyCreate) {
    return apiRequest<ApiKeyCreatedOut>("/api/api-keys", {
      method: "POST",
      body,
    });
  },
  revokeApiKey(apiKeyId: string) {
    return apiRequest<ApiKeyOut>(`/api/api-keys/${apiKeyId}/revoke`, {
      method: "POST",
    });
  },

  // ---------------- Webhook Triggers ----------------
  listWebhookTriggers(enabled?: boolean) {
    return apiRequest<WebhookTriggerOut[]>(
      `/api/webhooks/triggers${buildQueryString({ enabled })}`
    );
  },
  createWebhookTrigger(body: WebhookTriggerCreate) {
    return apiRequest<WebhookTriggerOut>("/api/webhooks/triggers", {
      method: "POST",
      body,
    });
  },
  updateWebhookTrigger(triggerId: string, body: WebhookTriggerUpdate) {
    return apiRequest<WebhookTriggerOut>(`/api/webhooks/triggers/${triggerId}`, {
      method: "PATCH",
      body,
    });
  },
  deleteWebhookTrigger(triggerId: string) {
    return apiRequest<null>(`/api/webhooks/triggers/${triggerId}`, {
      method: "DELETE",
    });
  },

  // ---------------- Webhook Deliveries ----------------
  listWebhookDeliveries(params: {
    trigger_code?: string;
    status?: DeliveryStatus;
    page?: number;
    page_size?: number;
  }) {
    return apiRequest<PageData<WebhookDeliveryOut>>(
      `/api/webhooks/deliveries${buildQueryString(params)}`
    );
  },

  // ---------------- 在线模拟外部系统入站调用 ----------------
  invokeWebhook(
    triggerCode: string,
    apiKey: string,
    payload: Record<string, unknown>
  ) {
    return apiRequest<WebhookInvokeOut>(
      `/api/hooks/${encodeURIComponent(triggerCode)}`,
      {
        method: "POST",
        skipAuth: true,
        headers: {
          "X-API-Key": apiKey.trim(),
        },
        body: payload,
      }
    );
  },
};
