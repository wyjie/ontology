import type { PageData } from "@/types/api";
import type {
  WorkflowCreate,
  WorkflowOut,
  WorkflowRunOut,
  WorkflowRunStatus,
  WorkflowStatus,
  WorkflowTriggerCreate,
  WorkflowTriggerOut,
  WorkflowTriggerUpdate,
  WorkflowUpdate,
  WorkflowVersionOut,
} from "@/types/workflow";
import { apiRequest, buildQueryString } from "./client";

export const workflowApi = {
  listWorkflows(status?: WorkflowStatus) {
    return apiRequest<WorkflowOut[]>(
      `/api/workflows${buildQueryString({ status })}`
    );
  },
  getWorkflow(workflowId: string) {
    return apiRequest<WorkflowOut>(`/api/workflows/${workflowId}`);
  },
  createWorkflow(body: WorkflowCreate) {
    return apiRequest<WorkflowOut>("/api/workflows", {
      method: "POST",
      body,
    });
  },
  updateWorkflow(workflowId: string, body: WorkflowUpdate) {
    return apiRequest<WorkflowOut>(`/api/workflows/${workflowId}`, {
      method: "PATCH",
      body,
    });
  },
  deleteWorkflow(workflowId: string) {
    return apiRequest<null>(`/api/workflows/${workflowId}`, {
      method: "DELETE",
    });
  },
  publishWorkflow(workflowId: string, changelog?: string | null) {
    return apiRequest<WorkflowVersionOut>(`/api/workflows/${workflowId}/publish`, {
      method: "POST",
      body: { changelog: changelog || null },
    });
  },
  listVersions(workflowId: string) {
    return apiRequest<WorkflowVersionOut[]>(
      `/api/workflows/${workflowId}/versions`
    );
  },

  // ---------------- WorkflowTrigger ----------------
  listTriggers(workflowId: string) {
    return apiRequest<WorkflowTriggerOut[]>(
      `/api/workflows/${workflowId}/triggers`
    );
  },
  createTrigger(workflowId: string, body: WorkflowTriggerCreate) {
    return apiRequest<WorkflowTriggerOut>(
      `/api/workflows/${workflowId}/triggers`,
      {
        method: "POST",
        body,
      }
    );
  },
  updateTrigger(triggerId: string, body: WorkflowTriggerUpdate) {
    return apiRequest<WorkflowTriggerOut>(`/api/workflow-triggers/${triggerId}`, {
      method: "PATCH",
      body,
    });
  },
  deleteTrigger(triggerId: string) {
    return apiRequest<null>(`/api/workflow-triggers/${triggerId}`, {
      method: "DELETE",
    });
  },

  // ---------------- WorkflowRun ----------------
  listRuns(params: {
    workflow_id?: string;
    status?: WorkflowRunStatus;
    page?: number;
    page_size?: number;
  }) {
    return apiRequest<PageData<WorkflowRunOut>>(
      `/api/workflow-runs${buildQueryString(params)}`
    );
  },
  getRun(runId: string) {
    return apiRequest<WorkflowRunOut>(`/api/workflow-runs/${runId}`);
  },
};
