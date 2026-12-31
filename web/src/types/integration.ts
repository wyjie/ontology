export type ApiKeyScope =
  | "*"
  | "ontology:read"
  | "ontology:write"
  | "knowledge:read"
  | "knowledge:write"
  | "media:write"
  | "action:execute"
  | "action:execute_approved"
  | "webhook:invoke";

export interface ApiKeyCreate {
  name: string;
  scopes: ApiKeyScope[];
  expires_in_days?: number | null;
}

export interface ApiKeyOut {
  id: string;
  tenant_id: string;
  name: string;
  key_prefix: string;
  scopes: string[];
  status: "active" | "revoked" | string;
  expires_at: string | null;
  last_used_at: string | null;
  created_by: string | null;
  created_at: string;
}

export interface ApiKeyCreatedOut extends ApiKeyOut {
  raw_key: string;
}

export type WebhookLinkDirection = "out" | "in";
export type DeliveryStatus = "success" | "failed";

export interface FieldMappingRule {
  source: string;
  target: string;
  value_map?: Record<string, unknown> | null;
  default?: unknown;
  required: boolean;
}

export interface LinkRule {
  link_type_code: string;
  direction: WebhookLinkDirection;
  peer_object_type_code: string;
  peer_external_id_path: string;
  ignore_missing_peer: boolean;
  replace_existing: boolean;
}

export interface WebhookTriggerCreate {
  code: string;
  name: string;
  description?: string | null;
  target_object_type_code: string;
  external_id_path: string;
  field_mappings: FieldMappingRule[];
  link_rules: LinkRule[];
  enabled: boolean;
}

export interface WebhookTriggerUpdate {
  name?: string;
  description?: string | null;
  external_id_path?: string;
  field_mappings?: FieldMappingRule[];
  link_rules?: LinkRule[];
  enabled?: boolean;
}

export interface WebhookTriggerOut {
  id: string;
  tenant_id: string;
  code: string;
  name: string;
  description: string | null;
  target_object_type_id: string;
  external_id_path: string;
  field_mappings: FieldMappingRule[];
  link_rules: LinkRule[];
  enabled: boolean;
  created_at: string;
  updated_at: string;
}

export interface WebhookInvokeOut {
  delivery_id: string;
  trigger_code: string;
  object_id: string;
  external_id: string;
  created: boolean;
  embedding_status: string;
  event_id: string | null;
  linked_ids: string[];
  skipped_links: Record<string, unknown>[];
}

export interface WebhookDeliveryOut {
  id: string;
  tenant_id: string;
  trigger_id: string | null;
  trigger_code: string;
  api_key_id: string | null;
  status: DeliveryStatus;
  request_payload: Record<string, unknown>;
  mapped_result: Record<string, unknown> | null;
  error_message: string | null;
  duration_ms: number;
  created_at: string;
}
