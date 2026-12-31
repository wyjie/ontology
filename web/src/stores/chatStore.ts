import { create } from "zustand";
import type { ChatMessage, ChatSession } from "@/types/chat";

function storageKey(scopeKey: string) {
  return `ontology_chat_sessions_v1:${scopeKey}`;
}

function loadSessions(scopeKey: string): ChatSession[] {
  try {
    const raw = localStorage.getItem(storageKey(scopeKey));
    if (!raw) return [];
    const parsed = JSON.parse(raw) as ChatSession[];
    // 清理刷新页面残留的 streaming 标志与历史未闭合的 running 工具步状态
    return parsed.map((s) => ({
      ...s,
      status: s.status === "streaming" ? "idle" : s.status,
      messages: s.messages.map((m) => {
        const reconciledSteps = m.toolSteps?.map((step) => {
          if (step.status !== "running") return step;
          if (m.pendingApproval && !m.approvalResolved) {
            return { ...step, status: "waiting_approval" as const };
          }
          if (m.approvalResolved?.decision === "reject") {
            return { ...step, status: "rejected" as const };
          }
          return { ...step, status: "done" as const };
        });
        return {
          ...m,
          streaming: false,
          ...(reconciledSteps ? { toolSteps: reconciledSteps } : {}),
        };
      }),
    }));
  } catch {
    return [];
  }
}

function saveSessions(scopeKey: string, sessions: ChatSession[]) {
  if (!scopeKey) return;
  try {
    localStorage.setItem(storageKey(scopeKey), JSON.stringify(sessions.slice(0, 30)));
  } catch {
    // ignore quota errors
  }
}

function makeThreadId(): string {
  if (typeof crypto !== "undefined" && crypto.randomUUID) {
    return crypto.randomUUID().replace(/-/g, "");
  }
  return `${Date.now().toString(16)}${Math.random().toString(16).slice(2, 14)}`;
}

interface ChatState {
  scopeKey: string;
  sessions: ChatSession[];
  activeThreadId: string | null;
  hydrate: (scopeKey: string) => void;
  createSession: () => string;
  selectSession: (threadId: string) => void;
  deleteSession: (threadId: string) => void;
  mutateSession: (
    threadId: string,
    updater: (session: ChatSession) => ChatSession
  ) => void;
  appendMessage: (threadId: string, msg: ChatMessage) => void;
  updateMessage: (
    threadId: string,
    msgId: string,
    updater: (msg: ChatMessage) => ChatMessage
  ) => void;
}

export const useChatStore = create<ChatState>((set, get) => ({
  scopeKey: "",
  sessions: [],
  activeThreadId: null,

  hydrate(scopeKey) {
    if (get().scopeKey === scopeKey && get().sessions.length > 0) return;
    const loaded = loadSessions(scopeKey);
    if (loaded.length > 0) {
      set({ scopeKey, sessions: loaded, activeThreadId: loaded[0].threadId });
    } else {
      const tid = makeThreadId();
      const first: ChatSession = {
        threadId: tid,
        title: "新对话",
        messages: [],
        status: "idle",
        updatedAt: new Date().toISOString(),
      };
      saveSessions(scopeKey, [first]);
      set({ scopeKey, sessions: [first], activeThreadId: tid });
    }
  },

  createSession() {
    const tid = makeThreadId();
    const session: ChatSession = {
      threadId: tid,
      title: "新对话",
      messages: [],
      status: "idle",
      updatedAt: new Date().toISOString(),
    };
    const next = [session, ...get().sessions];
    saveSessions(get().scopeKey, next);
    set({ sessions: next, activeThreadId: tid });
    return tid;
  },

  selectSession(threadId) {
    set({ activeThreadId: threadId });
  },

  deleteSession(threadId) {
    const remaining = get().sessions.filter((s) => s.threadId !== threadId);
    if (remaining.length === 0) {
      const tid = makeThreadId();
      const fresh: ChatSession = {
        threadId: tid,
        title: "新对话",
        messages: [],
        status: "idle",
        updatedAt: new Date().toISOString(),
      };
      saveSessions(get().scopeKey, [fresh]);
      set({ sessions: [fresh], activeThreadId: tid });
      return;
    }
    const activeThreadId =
      get().activeThreadId === threadId ? remaining[0].threadId : get().activeThreadId;
    saveSessions(get().scopeKey, remaining);
    set({ sessions: remaining, activeThreadId });
  },

  mutateSession(threadId, updater) {
    const next = get().sessions.map((s) =>
      s.threadId === threadId ? updater(s) : s
    );
    saveSessions(get().scopeKey, next);
    set({ sessions: next });
  },

  appendMessage(threadId, msg) {
    get().mutateSession(threadId, (s) => {
      const title =
        s.messages.length === 0 && msg.role === "user"
          ? msg.content.slice(0, 22) + (msg.content.length > 22 ? "…" : "")
          : s.title;
      return {
        ...s,
        title,
        messages: [...s.messages, msg],
        updatedAt: new Date().toISOString(),
      };
    });
  },

  updateMessage(threadId, msgId, updater) {
    get().mutateSession(threadId, (s) => ({
      ...s,
      messages: s.messages.map((m) => (m.id === msgId ? updater(m) : m)),
      updatedAt: new Date().toISOString(),
    }));
  },
}));
