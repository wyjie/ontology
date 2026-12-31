import { apiRequest, buildQueryString } from "@/api/client";
import type { PageData } from "@/types/api";
import type {
  DocLinkRelation,
  DocStatus,
  DocType,
  KnowledgeChunkOut,
  KnowledgeDocumentOut,
  KnowledgeDocumentUpdate,
  KnowledgeSearchOut,
  KnowledgeSearchRequest,
  MarkdownDocumentCreate,
} from "@/types/knowledge";

export interface UploadDocumentParams {
  file: File;
  title?: string;
  doc_type?: DocType;
  tags?: string[];
  object_ids?: string[];
  relation?: DocLinkRelation;
  chunk_size?: number;
  chunk_overlap?: number;
}

export const knowledgeApi = {
  uploadDocument: (params: UploadDocumentParams) => {
    const fd = new FormData();
    fd.append("file", params.file);
    if (params.title?.trim()) fd.append("title", params.title.trim());
    fd.append("doc_type", params.doc_type || "prd");
    if (params.tags && params.tags.length > 0) {
      fd.append("tags", JSON.stringify(params.tags));
    }
    if (params.object_ids && params.object_ids.length > 0) {
      fd.append("object_ids", JSON.stringify(params.object_ids));
    }
    fd.append("relation", params.relation || "primary");
    if (params.chunk_size) fd.append("chunk_size", String(params.chunk_size));
    if (params.chunk_overlap !== undefined) {
      fd.append("chunk_overlap", String(params.chunk_overlap));
    }
    return apiRequest<KnowledgeDocumentOut>("/api/knowledge/documents/upload", {
      method: "POST",
      body: fd,
    });
  },

  createMarkdownDocument: (payload: MarkdownDocumentCreate) =>
    apiRequest<KnowledgeDocumentOut>("/api/knowledge/documents/markdown", {
      method: "POST",
      body: payload,
    }),

  listDocuments: (params?: {
    doc_type?: DocType | "";
    status?: DocStatus | "";
    object_id?: string;
    keyword?: string;
    page?: number;
    page_size?: number;
  }) =>
    apiRequest<PageData<KnowledgeDocumentOut>>(
      `/api/knowledge/documents${buildQueryString(params)}`
    ),

  getDocument: (docId: string) =>
    apiRequest<KnowledgeDocumentOut>(`/api/knowledge/documents/${docId}`),

  updateDocument: (docId: string, payload: KnowledgeDocumentUpdate) =>
    apiRequest<KnowledgeDocumentOut>(`/api/knowledge/documents/${docId}`, {
      method: "PATCH",
      body: payload,
    }),

  deleteDocument: (docId: string) =>
    apiRequest<null>(`/api/knowledge/documents/${docId}`, {
      method: "DELETE",
    }),

  listChunks: (docId: string, page = 1, pageSize = 100) =>
    apiRequest<PageData<KnowledgeChunkOut>>(
      `/api/knowledge/documents/${docId}/chunks${buildQueryString({
        page,
        page_size: pageSize,
      })}`
    ),

  reparseDocument: (docId: string) =>
    apiRequest<KnowledgeDocumentOut>(`/api/knowledge/documents/${docId}/reparse`, {
      method: "POST",
    }),

  bindLinks: (docId: string, objectIds: string[], relation: DocLinkRelation = "primary") =>
    apiRequest<KnowledgeDocumentOut>(`/api/knowledge/documents/${docId}/links`, {
      method: "POST",
      body: { object_ids: objectIds, relation },
    }),

  unbindLink: (docId: string, objectId: string) =>
    apiRequest<KnowledgeDocumentOut>(
      `/api/knowledge/documents/${docId}/links/${objectId}`,
      { method: "DELETE" }
    ),

  search: (payload: KnowledgeSearchRequest) =>
    apiRequest<KnowledgeSearchOut>("/api/knowledge/search", {
      method: "POST",
      body: payload,
    }),
};
