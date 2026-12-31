import type { GraphDirection } from "@/types/ontology";

export type DocType = "prd" | "test_report" | "design" | "manual" | "other";
export type DocStatus = "queued" | "parsing" | "embedding" | "ready" | "failed";
export type DocSourceType = "upload" | "markdown";
export type DocLinkRelation = "primary" | "reference" | "report";
export type KnowledgeSearchMode = "hybrid" | "vector" | "keyword";

export const DOC_TYPE_LABELS: Record<DocType, string> = {
  prd: "PRD 需求文档",
  test_report: "测试与复盘报告",
  design: "架构/设计方案",
  manual: "规范与手册",
  other: "其他文档",
};

export const DOC_STATUS_LABELS: Record<DocStatus, string> = {
  queued: "排队中",
  parsing: "阅读顺序解析中",
  embedding: "向量化中",
  ready: "已就绪",
  failed: "失败",
};

export const DOC_RELATION_LABELS: Record<DocLinkRelation, string> = {
  primary: "主文档",
  reference: "参考资料",
  report: "测试/评审报告",
};

export interface DocumentLinkOut {
  object_id: string;
  relation: DocLinkRelation | string;
  object_type_code: string | null;
  object_type_name: string | null;
  object_label: string | null;
  created_at: string;
}

export interface KnowledgeDocumentOut {
  id: string;
  tenant_id: string;
  title: string;
  doc_type: DocType;
  source_type: DocSourceType;
  file_name: string | null;
  file_ext: string;
  file_size: number;
  mime_type: string | null;
  content_sha256: string | null;
  storage_backend: string;
  storage_key: string | null;
  raw_markdown: string | null;
  status: DocStatus;
  chunk_count: number;
  parse_job_id: string | null;
  error_message: string | null;
  tags: string[];
  chunk_config: { chunk_size?: number; chunk_overlap?: number };
  created_by: string | null;
  created_at: string;
  updated_at: string;
  linked_object_ids: string[];
  links: DocumentLinkOut[];
}

export interface KnowledgeChunkOut {
  id: string;
  tenant_id: string;
  document_id: string;
  chunk_index: number;
  section_title: string | null;
  page_no: number | null;
  content: string;
  char_count: number;
  meta: {
    block_types?: string[];
    has_table?: boolean;
    has_code?: boolean;
    pages?: number[];
  };
  embedding_status: string;
  created_at: string;
}

export interface MarkdownDocumentCreate {
  title: string;
  content: string;
  doc_type: DocType;
  tags?: string[];
  object_ids?: string[];
  relation?: DocLinkRelation;
  chunk_size?: number;
  chunk_overlap?: number;
}

export interface KnowledgeDocumentUpdate {
  title?: string;
  doc_type?: DocType;
  tags?: string[];
  raw_markdown?: string;
  chunk_size?: number;
  chunk_overlap?: number;
}

export interface KnowledgeSearchRequest {
  query: string;
  search_mode?: KnowledgeSearchMode;
  rewrite_query?: boolean;
  use_rerank?: boolean;
  neighbor_window?: number;
  object_ids?: string[] | null;
  expand_depth?: number;
  expand_direction?: GraphDirection;
  doc_types?: DocType[] | null;
  document_ids?: string[] | null;
  top_k?: number;
  min_score?: number;
}

export interface KnowledgeSearchHitOut {
  chunk_id: string;
  document_id: string;
  document_title: string;
  doc_type: DocType;
  file_name: string | null;
  chunk_index: number;
  section_title: string | null;
  page_no: number | null;
  content: string;
  score: number;
  vector_score: number | null;
  keyword_score: number | null;
  rrf_score: number | null;
  rerank_score: number | null;
  matched_channels: string[];
  prev_context: string | null;
  next_context: string | null;
  expanded_content: string;
  meta: {
    block_types?: string[];
    has_table?: boolean;
    has_code?: boolean;
    pages?: number[];
  };
  linked_object_ids: string[];
}

export interface KnowledgeSearchOut {
  hits: KnowledgeSearchHitOut[];
  search_mode: KnowledgeSearchMode | string;
  rewritten_query: string | null;
  extracted_keywords: string[];
  rerank_applied: boolean;
  rerank_note: string | null;
  scoped_object_ids: string[];
  scoped_document_count: number | null;
}
