import type { LoginRequest, TokenResponse, UserOut } from "@/types/api";
import { apiRequest } from "./client";

export const authApi = {
  login(body: LoginRequest) {
    return apiRequest<TokenResponse>("/api/auth/login", {
      method: "POST",
      body,
      skipAuth: true,
    });
  },
  me() {
    return apiRequest<UserOut>("/api/auth/me", {
      method: "POST",
    });
  },
};
