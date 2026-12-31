import { create } from "zustand";
import { authApi } from "@/api/auth";
import {
  TENANT_CODE_STORAGE_KEY,
  TOKEN_STORAGE_KEY,
  registerUnauthorizedHandler,
} from "@/api/client";
import type { LoginRequest, UserOut } from "@/types/api";

interface AuthState {
  token: string | null;
  tenantCode: string;
  user: UserOut | null;
  hydrated: boolean;
  loading: boolean;
  login: (req: LoginRequest) => Promise<void>;
  fetchMe: () => Promise<void>;
  logout: () => void;
}

export const useAuthStore = create<AuthState>((set, get) => {
  registerUnauthorizedHandler(() => {
    set({ token: null, user: null, hydrated: true });
  });

  return {
    token: localStorage.getItem(TOKEN_STORAGE_KEY),
    tenantCode: localStorage.getItem(TENANT_CODE_STORAGE_KEY) || "",
    user: null,
    hydrated: false,
    loading: false,

    async login(req: LoginRequest) {
      set({ loading: true });
      try {
        const res = await authApi.login(req);
        localStorage.setItem(TOKEN_STORAGE_KEY, res.access_token);
        localStorage.setItem(TENANT_CODE_STORAGE_KEY, req.tenant_code.trim());
        set({
          token: res.access_token,
          tenantCode: req.tenant_code.trim(),
        });
        const me = await authApi.me();
        set({ user: me, hydrated: true, loading: false });
      } catch (err) {
        set({ loading: false });
        throw err;
      }
    },

    async fetchMe() {
      const token = get().token;
      if (!token) {
        set({ user: null, hydrated: true });
        return;
      }
      set({ loading: true });
      try {
        const me = await authApi.me();
        set({ user: me, hydrated: true, loading: false });
      } catch {
        localStorage.removeItem(TOKEN_STORAGE_KEY);
        set({ token: null, user: null, hydrated: true, loading: false });
      }
    },

    logout() {
      localStorage.removeItem(TOKEN_STORAGE_KEY);
      set({ token: null, user: null, hydrated: true });
    },
  };
});
