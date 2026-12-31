import { ShieldAlert, Sparkles } from "lucide-react";
import { useState } from "react";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { AgentChatPane } from "./AgentChatPane";
import { WorkflowApprovalsPane } from "./WorkflowApprovalsPane";

export function ChatCenterPage() {
  const [tab, setTab] = useState("agent");
  const [pendingCount, setPendingCount] = useState(0);

  return (
    <Tabs
      value={tab}
      onValueChange={setTab}
      className="flex h-full flex-col overflow-hidden"
    >
      <div className="flex items-center justify-between border-b border-border bg-card/50 px-5 py-2 shrink-0">
        <TabsList>
          <TabsTrigger value="agent">
            <Sparkles className="h-3.5 w-3.5" />
            本体 AI 对话 (Harness)
          </TabsTrigger>
          <TabsTrigger value="approvals">
            <ShieldAlert className="h-3.5 w-3.5" />
            流程待审批队列
            {pendingCount > 0 && (
              <span className="ml-1 rounded-full bg-amber-500 px-1.5 py-0.2 text-[10px] font-semibold text-white">
                {pendingCount}
              </span>
            )}
          </TabsTrigger>
        </TabsList>
      </div>

      <TabsContent value="agent" className="flex-1 overflow-hidden">
        <AgentChatPane />
      </TabsContent>

      <TabsContent value="approvals" className="flex-1 overflow-hidden">
        <WorkflowApprovalsPane onPendingCountChange={setPendingCount} />
      </TabsContent>
    </Tabs>
  );
}
