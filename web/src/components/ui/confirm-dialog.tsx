import { AlertTriangle, HelpCircle } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { useConfirmStore } from "@/stores/confirmStore";

export function ConfirmDialogHost() {
  const { open, options, close } = useConfirmStore();

  if (!options) return null;
  const isDestructive = options.variant === "destructive";

  return (
    <Dialog open={open} onOpenChange={(next) => !next && close(false)}>
      <DialogContent size="md" className="max-w-md">
        <DialogHeader>
          <div className="flex items-center gap-2.5">
            <div
              className={
                isDestructive
                  ? "flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-rose-500/12 text-rose-600 dark:text-rose-400"
                  : "flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-primary/12 text-primary"
              }
            >
              {isDestructive ? (
                <AlertTriangle className="h-4 w-4" />
              ) : (
                <HelpCircle className="h-4 w-4" />
              )}
            </div>
            <DialogTitle className="text-sm">{options.title}</DialogTitle>
          </div>
        </DialogHeader>

        {options.description && (
          <DialogBody className="py-3.5">
            <p className="text-xs text-muted-foreground leading-relaxed">
              {options.description}
            </p>
          </DialogBody>
        )}

        <DialogFooter>
          <Button variant="outline" size="sm" onClick={() => close(false)}>
            {options.cancelText || "取消"}
          </Button>
          <Button
            size="sm"
            variant={isDestructive ? "destructive" : "default"}
            onClick={() => close(true)}
            autoFocus
          >
            {options.confirmText || (isDestructive ? "确认删除" : "确定")}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
