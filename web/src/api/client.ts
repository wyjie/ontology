import type { ApiResponse } from "@/types/api";

export const TOKEN_STORAGE_KEY = "ontology_access_token";
export const TENANT_CODE_STORAGE_KEY = "ontology_tenant_code";

export class ApiError extends Error {
  code: number;
  status: number;
  data?: unknown;

  constructor(message: string, code: number, status: number, data?: unknown) {
    super(message);
    this.name = "ApiError";
    this.code = code;
    this.status = status;
    this.data = data;
  }
}

type UnauthorizedHandler = () => void;
let onUnauthorized: UnauthorizedHandler | null = null;

export function registerUnauthorizedHandler(handler: UnauthorizedHandler) {
  onUnauthorized = handler;
}

export function getStoredToken(): string | null {
  return localStorage.getItem(TOKEN_STORAGE_KEY);
}

export function buildQueryString(
  params?: Record<string, string | number | boolean | string[] | null | undefined>
): string {
  if (!params) return "";
  const sp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v === undefined || v === null || v === "") continue;
    if (Array.isArray(v)) {
      v.forEach((item) => sp.append(k, String(item)));
    } else {
      sp.set(k, String(v));
    }
  }
  const qs = sp.toString();
  return qs ? `?${qs}` : "";
}

interface RequestOptions extends Omit<RequestInit, "body"> {
  body?: unknown;
  skipAuth?: boolean;
}

export async function apiRequest<T>(
  url: string,
  options: RequestOptions = {}
): Promise<T> {
  const { body, skipAuth = false, headers: customHeaders, ...rest } = options;
  const headers = new Headers(customHeaders);

  const isFormData = typeof FormData !== "undefined" && body instanceof FormData;

  if (body !== undefined && !isFormData && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  if (!skipAuth) {
    const token = getStoredToken();
    if (token) {
      headers.set("Authorization", `Bearer ${token}`);
    }
  }

  const resp = await fetch(url, {
    ...rest,
    headers,
    body:
      body === undefined
        ? undefined
        : isFormData
          ? body
          : JSON.stringify(body),
  });

  if (resp.status === 401 && !skipAuth) {
    localStorage.removeItem(TOKEN_STORAGE_KEY);
    onUnauthorized?.();
  }

  let payload: ApiResponse<T> | null = null;
  const text = await resp.text();
  if (text) {
    try {
      payload = JSON.parse(text) as ApiResponse<T>;
    } catch {
      if (!resp.ok) {
        throw new ApiError(text.slice(0, 200) || `HTTP ${resp.status}`, resp.status, resp.status);
      }
      throw new ApiError("响应格式非有效 JSON", -1, resp.status);
    }
  }

  if (!resp.ok || !payload) {
    throw new ApiError(
      payload?.message || `请求失败 (HTTP ${resp.status})`,
      payload?.code ?? resp.status,
      resp.status,
      payload?.data
    );
  }

  if (payload.code !== 0) {
    throw new ApiError(
      payload.message || "业务请求失败",
      payload.code,
      resp.status,
      payload.data
    );
  }

  return payload.data;
}
