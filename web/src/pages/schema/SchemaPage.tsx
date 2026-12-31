import { Boxes, GitFork, Link2, RefreshCw, Zap } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { ApiError } from "@/api/client";
import { ontologyApi } from "@/api/ontology";
import { SchemaErGraph } from "@/components/ontology/SchemaErGraph";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useAuthStore } from "@/stores/authStore";
import { toast } from "@/stores/toastStore";
import type { ActionTypeOut, LinkTypeOut, ObjectTypeOut } from "@/types/ontology";
import { ActionTypesTab } from "./ActionTypesTab";
import { LinkTypesTab } from "./LinkTypesTab";
import { ObjectTypesTab } from "./ObjectTypesTab";

export function SchemaPage() {
  const { user } = useAuthStore();
  const isAdmin = user?.role === "admin";

  const [tab, setTab] = useState("objects");
  const [loading, setLoading] = useState(true);
  const [objectTypes, setObjectTypes] = useState<ObjectTypeOut[]>([]);
  const [linkTypes, setLinkTypes] = useState<LinkTypeOut[]>([]);
  const [actionTypes, setActionTypes] = useState<ActionTypeOut[]>([]);
  const [erEditTarget, setErEditTarget] = useState<ObjectTypeOut | null>(null);

  const loadAll = useCallback(async () => {
    setLoading(true);
    try {
      const [ots, lts, acts] = await Promise.all([
        ontologyApi.listObjectTypes(),
        ontologyApi.listLinkTypes(),
        ontologyApi.listActionTypes(),
      ]);
      setObjectTypes(ots);
      setLinkTypes(lts);
      setActionTypes(acts);
    } catch (err) {
      toast.error(
        "加载本体元模型失败",
        err instanceof ApiError ? err.message : String(err)
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadAll();
  }, [loadAll]);

  return (
    <div className="flex h-full flex-col overflow-hidden">
      <Tabs value={tab} onValueChange={setTab} className="flex flex-1 flex-col overflow-hidden">
        <div className="flex items-center justify-between gap-3 border-b border-border bg-card/50 px-5 py-2.5 shrink-0">
          <TabsList>
            <TabsTrigger value="objects">
              <Boxes className="h-3.5 w-3.5" />
              对象类型 ({objectTypes.length})
            </TabsTrigger>
            <TabsTrigger value="links">
              <Link2 className="h-3.5 w-3.5" />
              关系类型 ({linkTypes.length})
            </TabsTrigger>
            <TabsTrigger value="actions">
              <Zap className="h-3.5 w-3.5" />
              动作类型 ({actionTypes.length})
            </TabsTrigger>
            <TabsTrigger value="er">
              <GitFork className="h-3.5 w-3.5" />
              ER 模型关系图
            </TabsTrigger>
          </TabsList>

          <Button
            variant="outline"
            size="sm"
            onClick={loadAll}
            disabled={loading}
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
            刷新
          </Button>
        </div>

        <TabsContent value="objects" className="flex-1 overflow-y-auto p-5">
          <ObjectTypesTab
            items={objectTypes}
            isAdmin={isAdmin}
            onRefresh={loadAll}
            externalEditTarget={erEditTarget}
            onClearExternalEdit={() => setErEditTarget(null)}
          />
        </TabsContent>

        <TabsContent value="links" className="flex-1 overflow-y-auto p-5">
          <LinkTypesTab
            items={linkTypes}
            objectTypes={objectTypes}
            isAdmin={isAdmin}
            onRefresh={loadAll}
          />
        </TabsContent>

        <TabsContent value="actions" className="flex-1 overflow-y-auto p-5">
          <ActionTypesTab
            items={actionTypes}
            objectTypes={objectTypes}
            linkTypes={linkTypes}
            isAdmin={isAdmin}
            onRefresh={loadAll}
          />
        </TabsContent>

        <TabsContent value="er" className="flex-1 overflow-hidden p-5">
          <div className="flex h-full flex-col gap-2">
            <div className="flex items-center justify-between text-xs text-muted-foreground">
              <span>
                展示当前租户所有 ObjectType 与 LinkType 拓扑结构；
                {isAdmin ? "点击任意实体卡片可快速跳转编辑。" : "支持缩放与拖拽画布浏览。"}
              </span>
              <span className="font-mono">
                {objectTypes.length} Entities · {linkTypes.length} Relations
              </span>
            </div>
            <div className="flex-1 min-h-0">
              <SchemaErGraph
                objectTypes={objectTypes}
                linkTypes={linkTypes}
                onSelectObjectType={
                  isAdmin
                    ? (ot) => {
                        setTab("objects");
                        setErEditTarget(ot);
                      }
                    : undefined
                }
              />
            </div>
          </div>
        </TabsContent>
      </Tabs>
    </div>
  );
}
