import { Loader2 } from "lucide-react";
import { Suspense, lazy, useEffect } from "react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { AppShell } from "@/components/layout/AppShell";
import { ConfirmDialogHost } from "@/components/ui/confirm-dialog";
import { Toaster } from "@/components/ui/toaster";
import { TooltipProvider } from "@/components/ui/tooltip";
import { LoginPage } from "@/pages/login/LoginPage";
import { useAuthStore } from "@/stores/authStore";

const SchemaPage = lazy(() =>
  import("@/pages/schema/SchemaPage").then((m) => ({ default: m.SchemaPage }))
);
const ExplorerPage = lazy(() =>
  import("@/pages/explorer/ExplorerPage").then((m) => ({ default: m.ExplorerPage }))
);
const ChatCenterPage = lazy(() =>
  import("@/pages/chat/ChatCenterPage").then((m) => ({ default: m.ChatCenterPage }))
);
const WorkflowListPage = lazy(() =>
  import("@/pages/workflows/WorkflowListPage").then((m) => ({
    default: m.WorkflowListPage,
  }))
);
const WorkflowEditorPage = lazy(() =>
  import("@/pages/workflows/WorkflowEditorPage").then((m) => ({
    default: m.WorkflowEditorPage,
  }))
);
const WorkflowRunPage = lazy(() =>
  import("@/pages/workflows/WorkflowRunPage").then((m) => ({
    default: m.WorkflowRunPage,
  }))
);
const IntegrationsPage = lazy(() =>
  import("@/pages/integrations/IntegrationsPage").then((m) => ({
    default: m.IntegrationsPage,
  }))
);
const KnowledgePage = lazy(() =>
  import("@/pages/knowledge/KnowledgePage").then((m) => ({
    default: m.KnowledgePage,
  }))
);

function PageFallback() {
  return (
    <div className="flex h-full w-full items-center justify-center text-xs text-muted-foreground gap-2">
      <Loader2 className="h-4 w-4 animate-spin text-primary" />
      加载工作区模块...
    </div>
  );
}

function ProtectedRoute({ children }: { children: React.ReactNode }) {
  const { token, user, hydrated, fetchMe } = useAuthStore();

  useEffect(() => {
    if (!hydrated) {
      fetchMe();
    }
  }, [hydrated, fetchMe]);

  if (!hydrated) {
    return (
      <div className="flex h-screen w-screen items-center justify-center bg-background text-muted-foreground gap-2 text-xs">
        <Loader2 className="h-4 w-4 animate-spin text-primary" />
        正在校验登录态...
      </div>
    );
  }

  if (!token || !user) {
    return <Navigate to="/login" replace />;
  }

  return <>{children}</>;
}

export function App() {
  return (
    <TooltipProvider delayDuration={250}>
      <BrowserRouter>
        <Routes>
          <Route path="/login" element={<LoginPage />} />
          <Route
            path="/"
            element={
              <ProtectedRoute>
                <AppShell />
              </ProtectedRoute>
            }
          >
            <Route index element={<Navigate to="/schema" replace />} />
            <Route
              path="schema"
              element={
                <Suspense fallback={<PageFallback />}>
                  <SchemaPage />
                </Suspense>
              }
            />
            <Route
              path="explorer"
              element={
                <Suspense fallback={<PageFallback />}>
                  <ExplorerPage />
                </Suspense>
              }
            />
            <Route
              path="knowledge"
              element={
                <Suspense fallback={<PageFallback />}>
                  <KnowledgePage />
                </Suspense>
              }
            />
            <Route
              path="chat"
              element={
                <Suspense fallback={<PageFallback />}>
                  <ChatCenterPage />
                </Suspense>
              }
            />
            <Route
              path="workflows"
              element={
                <Suspense fallback={<PageFallback />}>
                  <WorkflowListPage />
                </Suspense>
              }
            />
            <Route
              path="workflows/:workflowId/edit"
              element={
                <Suspense fallback={<PageFallback />}>
                  <WorkflowEditorPage />
                </Suspense>
              }
            />
            <Route
              path="workflows/:workflowId/run"
              element={
                <Suspense fallback={<PageFallback />}>
                  <WorkflowRunPage />
                </Suspense>
              }
            />
            <Route
              path="integrations"
              element={
                <Suspense fallback={<PageFallback />}>
                  <IntegrationsPage />
                </Suspense>
              }
            />
          </Route>
          <Route path="*" element={<Navigate to="/schema" replace />} />
        </Routes>
        <Toaster />
        <ConfirmDialogHost />
      </BrowserRouter>
    </TooltipProvider>
  );
}
