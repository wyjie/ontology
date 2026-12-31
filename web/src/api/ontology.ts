import type { PageData } from "@/types/api";
import type {
  ActionExecuteOut,
  ActionTypeCreate,
  ActionTypeOut,
  ActionTypeUpdate,
  EmbeddingSyncOut,
  EventOut,
  GraphDirection,
  GraphOut,
  HybridSearchOut,
  HybridSearchRequest,
  LinkCreate,
  LinkOut,
  LinkTypeCreate,
  LinkTypeOut,
  LinkTypeUpdate,
  ObjectCreate,
  ObjectOut,
  ObjectTypeCreate,
  ObjectTypeOut,
  ObjectTypeUpdate,
  ObjectUpdate,
  SchemaStatus,
} from "@/types/ontology";
import { apiRequest, buildQueryString } from "./client";

export const ontologyApi = {
  // ---------------- ObjectType ----------------
  listObjectTypes(status?: SchemaStatus) {
    return apiRequest<ObjectTypeOut[]>(
      `/api/ontology/object-types${buildQueryString({ status })}`
    );
  },
  createObjectType(body: ObjectTypeCreate) {
    return apiRequest<ObjectTypeOut>("/api/ontology/object-types", {
      method: "POST",
      body,
    });
  },
  updateObjectType(id: string, body: ObjectTypeUpdate) {
    return apiRequest<ObjectTypeOut>(`/api/ontology/object-types/${id}`, {
      method: "PATCH",
      body,
    });
  },
  deleteObjectType(id: string) {
    return apiRequest<null>(`/api/ontology/object-types/${id}`, {
      method: "DELETE",
    });
  },

  // ---------------- LinkType ----------------
  listLinkTypes(status?: SchemaStatus) {
    return apiRequest<LinkTypeOut[]>(
      `/api/ontology/link-types${buildQueryString({ status })}`
    );
  },
  createLinkType(body: LinkTypeCreate) {
    return apiRequest<LinkTypeOut>("/api/ontology/link-types", {
      method: "POST",
      body,
    });
  },
  updateLinkType(id: string, body: LinkTypeUpdate) {
    return apiRequest<LinkTypeOut>(`/api/ontology/link-types/${id}`, {
      method: "PATCH",
      body,
    });
  },
  deleteLinkType(id: string) {
    return apiRequest<null>(`/api/ontology/link-types/${id}`, {
      method: "DELETE",
    });
  },

  // ---------------- ActionType ----------------
  listActionTypes(status?: SchemaStatus) {
    return apiRequest<ActionTypeOut[]>(
      `/api/ontology/actions${buildQueryString({ status })}`
    );
  },
  createActionType(body: ActionTypeCreate) {
    return apiRequest<ActionTypeOut>("/api/ontology/actions", {
      method: "POST",
      body,
    });
  },
  updateActionType(id: string, body: ActionTypeUpdate) {
    return apiRequest<ActionTypeOut>(`/api/ontology/actions/${id}`, {
      method: "PATCH",
      body,
    });
  },
  deleteActionType(id: string) {
    return apiRequest<null>(`/api/ontology/actions/${id}`, {
      method: "DELETE",
    });
  },
  executeAction(actionCode: string, params: Record<string, unknown>) {
    return apiRequest<ActionExecuteOut>(
      `/api/ontology/actions/${encodeURIComponent(actionCode)}/execute`,
      {
        method: "POST",
        body: { params },
      }
    );
  },

  // ---------------- Objects ----------------
  listObjects(params: {
    object_type_code?: string;
    state?: string;
    keyword?: string;
    page?: number;
    page_size?: number;
  }) {
    return apiRequest<PageData<ObjectOut>>(
      `/api/ontology/objects${buildQueryString(params)}`
    );
  },
  getObject(objectId: string) {
    return apiRequest<ObjectOut>(`/api/ontology/objects/${objectId}`);
  },
  createObject(body: ObjectCreate) {
    return apiRequest<ObjectOut>("/api/ontology/objects", {
      method: "POST",
      body,
    });
  },
  updateObject(objectId: string, body: ObjectUpdate) {
    return apiRequest<ObjectOut>(`/api/ontology/objects/${objectId}`, {
      method: "PATCH",
      body,
    });
  },
  deleteObject(objectId: string) {
    return apiRequest<null>(`/api/ontology/objects/${objectId}`, {
      method: "DELETE",
    });
  },

  // ---------------- Links & Graph & Events ----------------
  listLinks(params: {
    link_type_code?: string;
    source_object_id?: string;
    target_object_id?: string;
    page?: number;
    page_size?: number;
  }) {
    return apiRequest<PageData<LinkOut>>(
      `/api/ontology/links${buildQueryString(params)}`
    );
  },
  createLink(body: LinkCreate) {
    return apiRequest<LinkOut>("/api/ontology/links", {
      method: "POST",
      body,
    });
  },
  deleteLink(linkId: string) {
    return apiRequest<null>(`/api/ontology/links/${linkId}`, {
      method: "DELETE",
    });
  },
  querySubgraph(
    objectId: string,
    params?: {
      depth?: number;
      direction?: GraphDirection;
      link_type_codes?: string[];
      max_nodes?: number;
    }
  ) {
    return apiRequest<GraphOut>(
      `/api/ontology/graph/${objectId}${buildQueryString(params)}`
    );
  },
  listEvents(params: {
    object_id?: string;
    object_type_id?: string;
    link_id?: string;
    event_type?: string;
    actor_type?: string;
    page?: number;
    page_size?: number;
  }) {
    return apiRequest<PageData<EventOut>>(
      `/api/ontology/events${buildQueryString(params)}`
    );
  },

  // ---------------- Hybrid Search & Embeddings ----------------
  hybridSearch(body: HybridSearchRequest) {
    return apiRequest<HybridSearchOut>("/api/ontology/search", {
      method: "POST",
      body,
    });
  },
  syncEmbeddings(body: {
    object_type_code?: string | null;
    include_failed?: boolean;
    force_rebuild?: boolean;
    limit?: number;
  }) {
    return apiRequest<EmbeddingSyncOut>("/api/ontology/embeddings/sync", {
      method: "POST",
      body,
    });
  },
};
