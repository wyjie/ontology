import type { PropertyDefinition } from "@/types/ontology";

export interface KnowledgeCitation {
  document_id: string;
  document_title: string;
  doc_type: string;
  section_title?: string | null;
  page_no?: number | null;
  chunk_index: number;
  score?: number | null;
  matched_channels?: string[];
}

export interface ToolStep {
  id: string;
  name: string;
  args?: Record<string, unknown>;
  outputPreview?: string;
  citations?: KnowledgeCitation[];
  status: "running" | "waiting_approval" | "done" | "rejected";
}

export interface PendingApprovalPayload {
  type?: "action_approval" | "human_approval" | string;
  action_code?: string;
  action_name?: string;
  title?: string;
  node_id?: string;
  node_name?: string;
  description?: string | null;
  input_schema?: PropertyDefinition[];
  params?: Record<string, unknown>;
  payload?: Record<string, unknown>;
}

export type FeedbackCategory =
  | "factual_error"
  | "bad_citation"
  | "missing_info"
  | "approval_mismatch"
  | "other";

export interface MessageFeedback {
  score: 1 | -1;
  category?: FeedbackCategory | null;
  comment?: string | null;
}

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  traceId?: string | null;
  feedback?: MessageFeedback | null;
  toolSteps?: ToolStep[];
  pendingApproval?: PendingApprovalPayload | null;
  approvalResolved?: {
    decision: "approve" | "reject";
    comment?: string;
    editedParams?: Record<string, unknown> | null;
  } | null;
  error?: string | null;
  streaming?: boolean;
  createdAt: string;
}

export interface ChatSession {
  threadId: string;
  title: string;
  messages: ChatMessage[];
  status: "idle" | "streaming" | "waiting_approval";
  updatedAt: string;
}

export interface ApprovalResumeRequest {
  decision: "approve" | "reject";
  edited_params?: Record<string, unknown> | null;
  comment?: string | null;
}
