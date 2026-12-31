import { AlertCircle, CheckCircle2, Info, X } from "lucide-react";
import { useToastStore } from "@/stores/toastStore";
import { cn } from "@/lib/utils";

export function Toaster() {
  const { toasts, dismiss } = useToastStore();

  if (toasts.length === 0) return null;

  return (
    <div className="fixed bottom-4 right-4 z-[100] flex flex-col gap-2 w-80 max-w-[92vw]">
      {toasts.map((t) => (
        <div
          key={t.id}
          className={cn(
            "flex items-start gap-2.5 rounded-lg border p-3 shadow-lg bg-card text-card-foreground",
            t.variant === "success" && "border-emerald-500/40",
            t.variant === "error" && "border-rose-500/40"
          )}
        >
          {t.variant === "success" && (
            <CheckCircle2 className="h-4 w-4 text-emerald-500 shrink-0 mt-0.5" />
          )}
          {t.variant === "error" && (
            <AlertCircle className="h-4 w-4 text-rose-500 shrink-0 mt-0.5" />
          )}
          {(!t.variant || t.variant === "default") && (
            <Info className="h-4 w-4 text-primary shrink-0 mt-0.5" />
          )}
          <div className="flex-1 min-w-0">
            <p className="text-xs font-medium leading-tight">{t.title}</p>
            {t.description && (
              <p className="text-[11px] text-muted-foreground mt-1 break-words">
                {t.description}
              </p>
            )}
          </div>
          <button
            onClick={() => dismiss(t.id)}
            className="text-muted-foreground hover:text-foreground"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      ))}
    </div>
  );
}
