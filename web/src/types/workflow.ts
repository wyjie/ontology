export type NodeType =
  | "start"
  | "llm"
  | "agent"
  | "ontology_query"
  | "ontology_action"
  | "knowledge_search"
  | "condition"
  | "human_approval"
  | "http"
  | "end";

export type WorkflowStatus = "draft" | "published" | "archived";
export type WorkflowRunStatus =
  | "running"
  | "waiting_approval"
  | "completed"
  | "failed"
  | "rejected";

export type SubscribedEventType =
  | "object.created"
  | "object.updated"
  | "object.state_changed"
  | "link.created"
  | "action.executed";

export interface GraphNode {
  id: string;
  type: NodeType;
  name: string;
  config: Record<string, unknown>;
  position?: { x: number; y: number } | null;
}

export interface GraphEdge {
  source: string;
  target: string;
  condition_key?: string | null;
}

export interface WorkflowGraph {
  nodes: GraphNode[];
  edges: GraphEdge[];
}

export interface WorkflowCreate {
  code: string;
  name: string;
  description?: string | null;
  draft_graph: WorkflowGraph;
}

export interface WorkflowUpdate {
  name?: string;
  description?: string | null;
  draft_graph?: WorkflowGraph;
  status?: "draft" | "archived";
}

export interface WorkflowOut {
  id: string;
  tenant_id: string;
  code: string;
  name: string;
  description: string | null;
  draft_graph: WorkflowGraph;
  published_version_id: string | null;
  status: WorkflowStatus;
  created_by: string | null;
  created_at: string;
  updated_at: string;
}

export interface WorkflowVersionOut {
  id: string;
  tenant_id: string;
  workflow_id: string;
  version_no: number;
  graph_json: WorkflowGraph;
  changelog: string | null;
  published_by: string | null;
  created_at: string;
}

export interface WorkflowTriggerCreate {
  name: string;
  event_type: SubscribedEventType;
  object_type_code?: string | null;
  filter_condition?: Record<string, unknown> | null;
  input_mapping: Record<string, unknown>;
  enabled: boolean;
}

export interface WorkflowTriggerUpdate {
  name?: string;
  event_type?: SubscribedEventType;
  object_type_code?: string | null;
  filter_condition?: Record<string, unknown> | null;
  input_mapping?: Record<string, unknown>;
  enabled?: boolean;
}

export interface WorkflowTriggerOut {
  id: string;
  tenant_id: string;
  workflow_id: string;
  name: string;
  event_type: SubscribedEventType;
  object_type_id: string | null;
  filter_condition: Record<string, unknown> | null;
  input_mapping: Record<string, unknown>;
  enabled: boolean;
  created_at: string;
  updated_at: string;
}

export interface WorkflowRunOut {
  id: string;
  tenant_id: string;
  workflow_id: string;
  workflow_version_id: string;
  thread_id: string;
  trigger_type: string;
  triggered_by: string | null;
  status: WorkflowRunStatus;
  input_data: Record<string, unknown>;
  output_data: Record<string, unknown> | null;
  pending_approval: Record<string, unknown> | null;
  node_traces: Record<string, unknown>[];
  error_message: string | null;
  started_at: string;
  finished_at: string | null;
  created_at: string;
  updated_at: string;
}
