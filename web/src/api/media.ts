import { apiRequest } from "./client";

export interface MediaUploadOut {
  media_id: string;
  url: string;
  filename: string;
  storage_backend: string;
  storage_key: string;
  mime_type: string;
  format: string;
  width: number;
  height: number;
  aspect_ratio: number;
  has_alpha_channel: boolean;
  has_alpha: boolean;
  file_size_bytes: number;
  sha256: string;
  warnings: string[];
}

export const mediaApi = {
  upload(
    file: File,
    options?: {
      checkSquare?: boolean;
      checkAlpha?: boolean;
    }
  ) {
    const form = new FormData();
    form.append("file", file);
    if (options?.checkSquare) form.append("check_square", "true");
    if (options?.checkAlpha) form.append("check_alpha", "true");
    return apiRequest<MediaUploadOut>("/api/media/upload", {
      method: "POST",
      body: form,
    });
  },
};
