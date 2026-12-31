import { create } from "zustand";

export interface ConfirmOptions {
  title: string;
  description?: string;
  confirmText?: string;
  cancelText?: string;
  variant?: "default" | "destructive";
}

interface ConfirmState {
  open: boolean;
  options: ConfirmOptions | null;
  resolver: ((accepted: boolean) => void) | null;
  ask: (options: ConfirmOptions) => Promise<boolean>;
  close: (accepted: boolean) => void;
}

export const useConfirmStore = create<ConfirmState>((set, get) => ({
  open: false,
  options: null,
  resolver: null,

  ask(options) {
    return new Promise<boolean>((resolve) => {
      // 若有未结束的旧确认弹窗，先安全关闭
      get().resolver?.(false);
      set({ open: true, options, resolver: resolve });
    });
  },

  close(accepted) {
    const res = get().resolver;
    set({ open: false, resolver: null });
    res?.(accepted);
  },
}));

/**
 * 全局命令式确认弹窗（替代浏览器原生 window.confirm）：
 *   if (!(await confirm({ title: "删除对象类型", description: "...", variant: "destructive" }))) return;
 */
export function confirm(options: ConfirmOptions): Promise<boolean> {
  return useConfirmStore.getState().ask(options);
}
