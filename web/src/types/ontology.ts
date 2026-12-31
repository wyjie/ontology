export type PropertyType =
  | "string"
  | "int"
  | "float"
  | "bool"
  | "date"
  | "datetime"
  | "enum"
  | "array"
  | "json";

export type Cardinality = "one_to_one" | "one_to_many" | "many_to_many";
export type SchemaStatus = "active" | "archived";
export type StateMode = "strict" | "warn";
export type GraphDirection = "out" | "in" | "both";
export type PropertyFilterOp =
  | "eq"
  | "ne"
  | "gt"
  | "gte"
  | "lt"
  | "lte"
  | "in"
  | "contains";

export interface PropertyDefinition {
  name: string;
  label: string;
  type: PropertyType;
  required: boolean;
  enum_values?: string[] | null;
  default?: unknown;
  ref_object_type_code?: string | null;
  description?: string | null;
}

export interface StateConfig {
  field: string;
  initial: string;
  mode: StateMode;
  transitions: Record<string, string[]>;
}

export interface EmbeddingConfig {
  enabled: boolean;
  fields: string[];
}

export interface ObjectTypeOut {
  id: string;
  tenant_id: string;
  code: string;
  name: string;
  description: string | null;
  title_field: string | null;
  properties_schema: PropertyDefinition[];
  state_config: StateConfig | null;
  embedding_config: EmbeddingConfig | null;
  status: SchemaStatus;
  created_at: string;
  updated_at: string;
}

export interface ObjectTypeCreate {
  code: string;
  name: string;
  description?: string | null;
  title_field?: string | null;
  properties_schema: PropertyDefinition[];
  state_config?: StateConfig | null;
  embedding_config?: EmbeddingConfig | null;
}

export interface ObjectTypeUpdate {
  name?: string;
  description?: string | null;
  title_field?: string | null;
  properties_schema?: PropertyDefinition[];
  state_config?: StateConfig | null;
  embedding_config?: EmbeddingConfig | null;
  status?: SchemaStatus;
}

export interface LinkTypeOut {
  id: string;
  tenant_id: string;
  code: string;
  name: string;
  reverse_name: string | null;
  description: string | null;
  source_type_id: string;
  target_type_id: string;
  cardinality: Cardinality;
  properties_schema: PropertyDefinition[];
  status: SchemaStatus;
  created_at: string;
  updated_at: string;
}

export interface LinkTypeCreate {
  code: string;
  name: string;
  reverse_name?: string | null;
  description?: string | null;
  source_type_id: string;
  target_type_id: string;
  cardinality: Cardinality;
  properties_schema?: PropertyDefinition[];
}

export interface LinkTypeUpdate {
  name?: string;
  reverse_name?: string | null;
  description?: string | null;
  cardinality?: Cardinality;
  properties_schema?: PropertyDefinition[];
  status?: SchemaStatus;
}

export type ActionOperation =
  | {
      type: "create_object";
      object_type_code: string;
      external_id_expr?: string | null;
      properties: Record<string, unknown>;
    }
  | {
      type: "update_object";
      object_id_expr: string;
      properties: Record<string, unknown>;
    }
  | {
      type: "create_link";
      link_type_code: string;
      source_id_expr: string;
      target_id_expr: string;
      properties?: Record<string, unknown>;
    }
  | {
      type: "replace_link";
      link_type_code: string;
      direction: "out" | "in";
      object_id_expr: string;
      peer_id_expr: string;
      properties?: Record<string, unknown>;
    }
  | {
      type: "delete_link";
      link_type_code: string;
      source_id_expr: string;
      target_id_expr: string;
    }
  | {
      type: "batch_create_objects";
      object_type_code: string;
      items_expr: string;
      default_properties?: Record<string, unknown>;
      external_id_field?: string | null;
      link_type_code?: string | null;
      link_direction?: "in" | "out";
      parent_object_id_expr?: string | null;
      link_properties?: Record<string, unknown>;
    };

export interface ActionTypeOut {
  id: string;
  tenant_id: string;
  code: string;
  name: string;
  description: string | null;
  input_schema: PropertyDefinition[];
  operations: ActionOperation[];
  require_approval: boolean;
  outbound_webhook_url: string | null;
  target_object_type_codes?: string[];
  status: SchemaStatus;
  created_at: string;
  updated_at: string;
}

export interface ActionTypeCreate {
  code: string;
  name: string;
  description?: string | null;
  input_schema: PropertyDefinition[];
  operations: ActionOperation[];
  require_approval: boolean;
  outbound_webhook_url?: string | null;
  target_object_type_codes?: string[];
}

export interface ActionTypeUpdate {
  name?: string;
  description?: string | null;
  input_schema?: PropertyDefinition[];
  operations?: ActionOperation[];
  require_approval?: boolean;
  outbound_webhook_url?: string | null;
  target_object_type_codes?: string[];
  status?: SchemaStatus;
}

export interface ActionExecuteOut {
  action_code: string;
  action_name: string;
  results: Record<string, unknown>[];
  affected_object_ids: string[];
  outbound_webhook_dispatched: boolean;
}

export interface ObjectOut {
  id: string;
  tenant_id: string;
  object_type_id: string;
  external_id: string | null;
  title: string;
  state: string | null;
  properties: Record<string, unknown>;
  embedding_status: "none" | "pending" | "ready" | "failed" | string;
  version: number;
  created_at: string;
  updated_at: string;
}

export interface ObjectCreate {
  object_type_code: string;
  external_id?: string | null;
  properties: Record<string, unknown>;
}

export interface ObjectUpdate {
  properties: Record<string, unknown>;
  expected_version?: number | null;
}

export interface LinkOut {
  id: string;
  tenant_id: string;
  link_type_id: string;
  source_object_id: string;
  target_object_id: string;
  properties: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

export interface LinkCreate {
  link_type_code: string;
  source_object_id: string;
  target_object_id: string;
  properties?: Record<string, unknown>;
}

export interface GraphOut {
  root_id: string;
  depth: number;
  nodes: ObjectOut[];
  edges: LinkOut[];
}

export interface EventOut {
  id: string;
  tenant_id: string;
  event_type: string;
  object_type_id: string | null;
  object_id: string | null;
  link_id: string | null;
  actor_type: string;
  actor_id: string | null;
  before_data: Record<string, unknown> | null;
  after_data: Record<string, unknown> | null;
  diff: Record<string, unknown> | null;
  created_at: string;
}

export interface PropertyFilter {
  field: string;
  op: PropertyFilterOp;
  value: unknown;
}

export interface HybridSearchRequest {
  query?: string | null;
  object_type_codes?: string[] | null;
  states?: string[] | null;
  property_filters?: PropertyFilter[];
  top_k?: number;
  min_score?: number;
  expand_depth?: number;
  expand_direction?: GraphDirection;
  expand_link_type_codes?: string[] | null;
  max_graph_nodes?: number;
}

export interface SearchHitOut {
  object: ObjectOut;
  score: number | null;
}

export interface HybridSearchOut {
  hits: SearchHitOut[];
  graph: {
    nodes: ObjectOut[];
    edges: LinkOut[];
  } | null;
}

export interface EmbeddingSyncOut {
  processed: number;
  succeeded: number;
  failed: number;
  skipped: number;
}
