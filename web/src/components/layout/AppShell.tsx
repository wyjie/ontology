import {
  BookOpen,
  Boxes,
  ChevronLeft,
  ChevronRight,
  ExternalLink,
  FileText,
  LogOut,
  Moon,
  Network,
  ShieldCheck,
  Sparkles,
  Sun,
  User,
  Webhook,
  Workflow,
} from "lucide-react";
import { useEffect, useState } from "react";
import { NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { workflowApi } from "@/api/workflow";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { SimpleTooltip } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";
import { useAuthStore } from "@/stores/authStore";
import { useThemeStore } from "@/stores/themeStore";

interface NavItem {
  to: string;
  label: string;
  icon: React.ComponentType<{ className?: string }>;
  badge?: string;
  phase?: "F2";
}

const NAV_ITEMS: NavItem[] = [
  { to: "/schema", label: "本体建模中心", icon: Boxes },
  { to: "/explorer", label: "数据与图谱", icon: Network },
  { to: "/knowledge", label: "知识库中心", icon: BookOpen },
  { to: "/chat", label: "AI 对话与审批", icon: Sparkles },
  { to: "/workflows", label: "流程编排画布", icon: Workflow },
  { to: "/integrations", label: "外部集成中心", icon: Webhook },
];

const ROUTE_TITLES: Record<string, { title: string; subtitle: string }> = {
  "/schema": {
    title: "本体建模中心",
    subtitle: "管理 ObjectType 元模型、LinkType 关系约束、ActionType 受控动作与 ER 关系图",
  },
  "/explorer": {
    title: "数据与图谱浏览器",
    subtitle: "动态 Schema 实例维护、pgvector 混合语义检索、1~3 跳交互式图谱、挂载文档与审计时间线",
  },
  "/knowledge": {
    title: "企业知识库中心 (RAG)",
    subtitle: "MD/TXT/DOCX/PDF 阅读顺序解析分块、本体实例多对多挂载与双路混合召回调试台",
  },
  "/chat": {
    title: "AI 对话与审批中心",
    subtitle: "自主本体 Agent SSE 流式对话、知识库溯源引用与 Human-in-the-Loop 审批中心",
  },
  "/workflows": {
    title: "流程应用与编排中心",
    subtitle: "管理全部业务与 AI 编排流程，一键运行已发布流程或进入全屏画布编排",
  },
  "/integrations": {
    title: "外部集成中心",
    subtitle: "租户 API Key 签发吊销、入站 Webhook 规则配置、在线模拟推送与调用日志排查",
  },
};

function resolveRouteMeta(pathname: string) {
  if (/^\/workflows\/[^/]+\/edit/.test(pathname)) {
    return {
      title: "可视化流程编排画布",
      subtitle: "10 类标准节点拖拽编排（含知识库检索）、Start 入参定义、版本发布、事件触发器与画布调试",
    };
  }
  if (/^\/workflows\/[^/]+\/run/.test(pathname)) {
    return {
      title: "流程运行与监控应用",
      subtitle: "表单化启动已发布流程、实时流式输出与原地审批，并查看专属历史运行记录",
    };
  }
  const key = Object.keys(ROUTE_TITLES).find((k) => pathname.startsWith(k)) || "/schema";
  return ROUTE_TITLES[key];
}

export function AppShell() {
  const [collapsed, setCollapsed] = useState(false);
  const [pendingCount, setPendingCount] = useState(0);
  const { user, tenantCode, logout } = useAuthStore();
  const { theme, toggleTheme } = useThemeStore();
  const location = useLocation();
  const navigate = useNavigate();

  // 定期刷新待人工审批的流程数量角标
  useEffect(() => {
    let active = true;
    const loadPending = async () => {
      try {
        const res = await workflowApi.listRuns({
          status: "waiting_approval",
          page: 1,
          page_size: 1,
        });
        if (active) setPendingCount(res.total);
      } catch {
        // 静默忽略角标轮询失败
      }
    };
    loadPending();
    const timer = setInterval(loadPending, 25000);
    return () => {
      active = false;
      clearInterval(timer);
    };
  }, [location.pathname]);

  const currentMeta = resolveRouteMeta(location.pathname);

  const handleLogout = () => {
    logout();
    navigate("/login", { replace: true });
  };

  return (
    <div className="flex h-screen w-screen overflow-hidden bg-background text-foreground">
      {/* 左侧导航栏 */}
      <aside
        className={cn(
          "flex flex-col border-r border-border bg-card transition-all duration-200 shrink-0",
          collapsed ? "w-[64px]" : "w-[232px]"
        )}
      >
        {/* Brand */}
        <div className="flex h-14 items-center justify-between border-b border-border px-3.5">
          <div className="flex items-center gap-2.5 min-w-0">
            <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-primary text-primary-foreground shadow-sm">
              <Network className="h-4 w-4" />
            </div>
            {!collapsed && (
              <div className="min-w-0">
                <div className="text-sm font-semibold tracking-tight truncate">
                  Ontology Studio
                </div>
                <div className="text-[10px] text-muted-foreground truncate">
                  Enterprise AI Workbench
                </div>
              </div>
            )}
          </div>
          <SimpleTooltip
            content={collapsed ? "展开侧边栏" : "收起侧边栏"}
            side="right"
          >
            <button
              onClick={() => setCollapsed((c) => !c)}
              className="rounded-md p-1 text-muted-foreground hover:bg-accent hover:text-foreground transition-colors"
            >
              {collapsed ? (
                <ChevronRight className="h-4 w-4" />
              ) : (
                <ChevronLeft className="h-4 w-4" />
              )}
            </button>
          </SimpleTooltip>
        </div>

        {/* Navigation Links */}
        <nav className="flex-1 space-y-1 p-2.5 overflow-y-auto">
          {!collapsed && (
            <div className="px-2 pb-1 pt-1 text-[10px] font-medium uppercase tracking-wider text-muted-foreground">
              核心工作区
            </div>
          )}
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            const showPending = item.to === "/chat" && pendingCount > 0;
            const linkEl = (
              <NavLink
                key={item.to}
                to={item.to}
                className={({ isActive }) =>
                  cn(
                    "group flex items-center gap-2.5 rounded-lg px-2.5 py-2 text-[13px] font-medium transition-colors relative",
                    isActive
                      ? "bg-primary/10 text-primary"
                      : "text-muted-foreground hover:bg-accent hover:text-foreground"
                  )
                }
              >
                <Icon className="h-4 w-4 shrink-0" />
                {!collapsed && (
                  <>
                    <span className="flex-1 truncate">{item.label}</span>
                    {showPending && (
                      <span className="flex h-5 min-w-[20px] items-center justify-center rounded-full bg-amber-500 px-1.5 text-[10px] font-semibold text-white">
                        {pendingCount}
                      </span>
                    )}
                    {item.phase && (
                      <span className="rounded bg-muted px-1.5 py-0.5 text-[10px] font-normal text-muted-foreground">
                        {item.phase}
                      </span>
                    )}
                  </>
                )}
                {collapsed && showPending && (
                  <span className="absolute right-1.5 top-1.5 h-2 w-2 rounded-full bg-amber-500" />
                )}
              </NavLink>
            );
            return collapsed ? (
              <SimpleTooltip key={item.to} content={item.label} side="right">
                {linkEl}
              </SimpleTooltip>
            ) : (
              linkEl
            );
          })}
        </nav>

        {/* 租户文档站外链入口 */}
        <div className="px-2.5 pb-2">
          {collapsed ? (
            <SimpleTooltip content="租户配置与开发文档" side="right">
              <a
                href={import.meta.env.VITE_DOCS_URL || "http://localhost:5175"}
                target="_blank"
                rel="noreferrer"
                className="flex items-center justify-center rounded-lg px-2.5 py-2 text-muted-foreground hover:bg-accent hover:text-foreground transition-colors"
              >
                <FileText className="h-4 w-4 shrink-0" />
              </a>
            </SimpleTooltip>
          ) : (
            <a
              href={import.meta.env.VITE_DOCS_URL || "http://localhost:5175"}
              target="_blank"
              rel="noreferrer"
              className="group flex items-center gap-2.5 rounded-lg border border-dashed border-border/80 bg-muted/30 px-2.5 py-2 text-[12px] font-medium text-muted-foreground hover:border-primary/40 hover:bg-primary/5 hover:text-primary transition-colors"
            >
              <FileText className="h-3.5 w-3.5 shrink-0" />
              <span className="flex-1 truncate">租户文档中心</span>
              <ExternalLink className="h-3 w-3 shrink-0 opacity-60 group-hover:opacity-100" />
            </a>
          )}
        </div>

        {/* Bottom Tenant & User Card */}
        <div className="border-t border-border p-2.5">
          {!collapsed ? (
            <div className="rounded-lg bg-muted/50 border border-border/60 p-2.5 space-y-2">
              <div className="flex items-center gap-2">
                <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-primary/15 text-primary">
                  {user?.role === "admin" ? (
                    <ShieldCheck className="h-3.5 w-3.5" />
                  ) : (
                    <User className="h-3.5 w-3.5" />
                  )}
                </div>
                <div className="min-w-0 flex-1">
                  <div className="text-xs font-medium truncate">
                    {user?.nickname || user?.username}
                  </div>
                  <div className="text-[10px] text-muted-foreground truncate font-mono">
                    {tenantCode || "tenant"} · {user?.role}
                  </div>
                </div>
              </div>
              <Button
                variant="outline"
                size="xs"
                className="w-full justify-center text-muted-foreground hover:text-foreground"
                onClick={handleLogout}
              >
                <LogOut className="h-3 w-3" />
                退出登录
              </Button>
            </div>
          ) : (
            <Button
              variant="ghost"
              size="icon"
              className="w-full text-muted-foreground hover:text-foreground"
              onClick={handleLogout}
              title="退出登录"
            >
              <LogOut className="h-4 w-4" />
            </Button>
          )}
        </div>
      </aside>

      {/* 主工作区 */}
      <div className="flex flex-1 flex-col min-w-0 overflow-hidden">
        {/* 顶栏 */}
        <header className="flex h-14 shrink-0 items-center justify-between border-b border-border bg-card/80 backdrop-blur px-5">
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <h1 className="text-sm font-semibold tracking-tight truncate">
                {currentMeta.title}
              </h1>
              {tenantCode && (
                <Badge variant="default" className="font-mono text-[10px]">
                  tenant:{tenantCode}
                </Badge>
              )}
              <Badge
                variant={user?.role === "admin" ? "info" : "secondary"}
                className="text-[10px]"
              >
                {user?.role === "admin" ? "租户管理员" : "普通成员"}
              </Badge>
            </div>
            <p className="text-[11px] text-muted-foreground truncate mt-0.5">
              {currentMeta.subtitle}
            </p>
          </div>

          <div className="flex items-center gap-2 shrink-0">
            <Button
              variant="outline"
              size="sm"
              onClick={toggleTheme}
              className="gap-1.5"
              title="切换浅色 / 深色主题"
            >
              {theme === "light" ? (
                <>
                  <Moon className="h-3.5 w-3.5" />
                  <span className="hidden sm:inline">深色模式</span>
                </>
              ) : (
                <>
                  <Sun className="h-3.5 w-3.5" />
                  <span className="hidden sm:inline">浅色模式</span>
                </>
              )}
            </Button>
          </div>
        </header>

        {/* 页面内容容器 */}
        <main className="flex-1 overflow-hidden">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
