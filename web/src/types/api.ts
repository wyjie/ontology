export interface ApiResponse<T> {
  code: number;
  message: string;
  data: T;
}

export interface PageData<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
}

export interface LoginRequest {
  tenant_code: string;
  username: string;
  password: string;
}

export interface TokenResponse {
  access_token: string;
  token_type: string;
  expires_in: number;
}

export interface UserOut {
  id: string;
  tenant_id: string;
  username: string;
  nickname: string | null;
  email: string | null;
  role: "admin" | "member" | string;
  status: string;
  last_login_at: string | null;
}
