import type { ApprovalResumeRequest, FeedbackCategory } from "@/types/chat";
import { apiRequest } from "./client";
import { type SseEvent, streamSsePost } from "./sse";

export interface ChatStreamBody {
  message: string;
  thread_id?: string;
  allow_actions?: boolean;
  custom_instructions?: string | null;
}

export interface SubmitFeedbackBody {
  trace_id: string;
  thread_id?: string | null;
  score: 1 | -1;
  category?: FeedbackCategory | null;
  comment?: string | null;
}

export const agentApi = {
  streamChat(
    body: ChatStreamBody,
    onEvent: (evt: SseEvent) => void,
    signal?: AbortSignal
  ) {
    return streamSsePost("/agent-api/chat/stream", body, onEvent, signal);
  },

  streamResumeChat(
    threadId: string,
    body: ApprovalResumeRequest,
    onEvent: (evt: SseEvent) => void,
    signal?: AbortSignal
  ) {
    return streamSsePost(
      `/agent-api/chat/${encodeURIComponent(threadId)}/resume/stream`,
      body,
      onEvent,
      signal
    );
  },

  runWorkflow(workflowId: string, inputData: Record<string, unknown>) {
    return apiRequest<Record<string, unknown>>(
      `/agent-api/workflows/${workflowId}/run`,
      {
        method: "POST",
        body: { input_data: inputData },
      }
    );
  },

  streamWorkflowRun(
    workflowId: string,
    inputData: Record<string, unknown>,
    onEvent: (evt: SseEvent) => void,
    signal?: AbortSignal
  ) {
    return streamSsePost(
      `/agent-api/workflows/${workflowId}/run/stream`,
      { input_data: inputData },
      onEvent,
      signal
    );
  },

  resumeWorkflowRun(runId: string, body: ApprovalResumeRequest) {
    return apiRequest<Record<string, unknown>>(
      `/agent-api/runs/${runId}/resume`,
      {
        method: "POST",
        body,
      }
    );
  },

  submitFeedback(body: SubmitFeedbackBody) {
    return apiRequest<Record<string, unknown>>("/agent-api/chat/feedback", {
      method: "POST",
      body,
    });
  },
};
