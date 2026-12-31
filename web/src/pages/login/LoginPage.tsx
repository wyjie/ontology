import {
  ArrowRight,
  Building2,
  Loader2,
  Lock,
  Moon,
  Network,
  Sparkles,
  Sun,
  User,
} from "lucide-react";
import { type FormEvent, useState } from "react";
import { useNavigate } from "react-router-dom";
import { ApiError } from "@/api/client";
import { Button } from "@/components/ui/button";
import { Input, Label } from "@/components/ui/input";
import { useAuthStore } from "@/stores/authStore";
import { useThemeStore } from "@/stores/themeStore";
import { toast } from "@/stores/toastStore";

export function LoginPage() {
  const [tenantCode, setTenantCode] = useState(
    () => localStorage.getItem("ontology_tenant_code") || ""
  );
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const { login, loading } = useAuthStore();
  const { theme, toggleTheme } = useThemeStore();
  const navigate = useNavigate();

  const showDemoAccounts =
    import.meta.env.VITE_ENABLE_DEMO_LOGIN === "true" ||
    (import.meta.env.DEV && import.meta.env.VITE_ENABLE_DEMO_LOGIN !== "false");

  const fillDemoAccount = (
    tenant: "realty_demo" | "rd_studio",
    role: "admin" | "member"
  ) => {
    setTenantCode(tenant);
    if (tenant === "realty_demo") {
      if (role === "admin") {
        setUsername("demo_admin");
        setPassword("Admin123!");
      } else {
        setUsername("broker_li");
        setPassword("Broker123!");
      }
    } else {
      if (role === "admin") {
        setUsername("rd_admin");
        setPassword("Admin123!");
      } else {
        setUsername("qa_lead");
        setPassword("Qa123456!");
      }
    }
    setErrorMsg(null);
  };

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setErrorMsg(null);
    if (!tenantCode.trim() || !username.trim() || !password) {
      setErrorMsg("请填写租户编码、用户名和密码");
      return;
    }
    try {
      await login({
        tenant_code: tenantCode.trim(),
        username: username.trim(),
        password,
      });
      toast.success("登录成功", `欢迎进入 ${tenantCode.trim()} 本体工作台`);
      navigate("/schema", { replace: true });
    } catch (err) {
      const msg =
        err instanceof ApiError ? err.message : "无法连接到后端服务，请检查服务是否启动";
      setErrorMsg(msg);
    }
  };

  return (
    <div className="relative flex min-h-screen w-full items-center justify-center bg-background px-4 overflow-hidden">
      {/* 背景细网格装饰 */}
      <div
        className="pointer-events-none absolute inset-0 opacity-[0.45] dark:opacity-[0.22]"
        style={{
          backgroundImage:
            "radial-gradient(hsl(var(--muted-foreground) / 0.25) 1px, transparent 1px)",
          backgroundSize: "24px 24px",
        }}
      />

      {/* 右上角明暗切换 */}
      <div className="absolute right-5 top-5 z-10">
        <Button variant="outline" size="sm" onClick={toggleTheme}>
          {theme === "light" ? (
            <>
              <Moon className="h-3.5 w-3.5" />
              深色
            </>
          ) : (
            <>
              <Sun className="h-3.5 w-3.5" />
              浅色
            </>
          )}
        </Button>
      </div>

      <div className="relative z-10 w-full max-w-[420px]">
        {/* Brand Header */}
        <div className="mb-6 text-center">
          <div className="mx-auto mb-3 flex h-12 w-12 items-center justify-center rounded-2xl bg-primary text-primary-foreground shadow-lg shadow-primary/25">
            <Network className="h-6 w-6" />
          </div>
          <h1 className="text-xl font-bold tracking-tight">Ontology Studio</h1>
          <p className="mt-1 text-xs text-muted-foreground">
            多租户企业本体建模、图谱检索与 LangGraph AI 智能体工作台
          </p>
        </div>

        {/* Login Card */}
        <div className="rounded-2xl border border-border bg-card p-6 shadow-xl shadow-black/5">
          <form onSubmit={handleSubmit} className="space-y-4">
            <div className="space-y-1.5">
              <Label htmlFor="tenant_code">租户编码 (Tenant Code)</Label>
              <div className="relative">
                <Building2 className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-muted-foreground" />
                <Input
                  id="tenant_code"
                  value={tenantCode}
                  onChange={(e) => setTenantCode(e.target.value)}
                  placeholder="例如：rd_studio"
                  className="pl-9 font-mono"
                  autoComplete="organization"
                />
              </div>
            </div>

            <div className="space-y-1.5">
              <Label htmlFor="username">用户名</Label>
              <div className="relative">
                <User className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-muted-foreground" />
                <Input
                  id="username"
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                  placeholder="例如：demo_admin"
                  className="pl-9"
                  autoComplete="username"
                />
              </div>
            </div>

            <div className="space-y-1.5">
              <Label htmlFor="password">密码</Label>
              <div className="relative">
                <Lock className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-muted-foreground" />
                <Input
                  id="password"
                  type="password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="请输入登录密码"
                  className="pl-9"
                  autoComplete="current-password"
                />
              </div>
            </div>

            {errorMsg && (
              <div className="rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-rose-600 dark:text-rose-300">
                {errorMsg}
              </div>
            )}

            <Button type="submit" className="w-full" disabled={loading}>
              {loading ? (
                <>
                  <Loader2 className="h-4 w-4 animate-spin" />
                  登录中...
                </>
              ) : (
                <>
                  进入工作台
                  <ArrowRight className="h-4 w-4" />
                </>
              )}
            </Button>
          </form>

          {/* 快捷填充演示账号（仅开发环境或显式设置 VITE_ENABLE_DEMO_LOGIN=true 时显示） */}
          {showDemoAccounts && (
            <div className="mt-5 border-t border-border pt-4 space-y-3">
              <div className="space-y-1.5">
                <div className="flex items-center gap-1.5 text-[11px] font-medium text-muted-foreground">
                  <Sparkles className="h-3.5 w-3.5 text-primary" />
                  场景 1：「星云研发管理中心 (rd_studio)」知识库 + 质量管理全流程
                </div>
                <div className="grid grid-cols-2 gap-2">
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    className="text-xs justify-center"
                    onClick={() => fillDemoAccount("rd_studio", "admin")}
                  >
                    研发管理员 (rd_admin)
                  </Button>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    className="text-xs justify-center"
                    onClick={() => fillDemoAccount("rd_studio", "member")}
                  >
                    质量负责人 (qa_lead)
                  </Button>
                </div>
              </div>

              <div className="space-y-1.5">
                <div className="flex items-center gap-1.5 text-[11px] font-medium text-muted-foreground">
                  <Building2 className="h-3.5 w-3.5 text-muted-foreground" />
                  场景 2：「星河房产 (realty_demo)」房产本体图谱演示租户
                </div>
                <div className="grid grid-cols-2 gap-2">
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    className="text-xs justify-center"
                    onClick={() => fillDemoAccount("realty_demo", "admin")}
                  >
                    管理员 (demo_admin)
                  </Button>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    className="text-xs justify-center"
                    onClick={() => fillDemoAccount("realty_demo", "member")}
                  >
                    经纪人 (broker_li)
                  </Button>
                </div>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
