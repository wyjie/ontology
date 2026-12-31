import type { CSSProperties } from "react";

const IMAGE_PROP_NAME_RE =
  /^(image|cover_image|cover|avatar|icon|thumbnail|poster|photo|picture|preview)_url$/i;

const IMAGE_URL_EXT_RE =
  /^https?:\/\/[^\s]+\.(png|webp|jpe?g|gif|svg)(\?[^\s]*)?(#[^\s]*)?$/i;

const PRIMARY_IMAGE_KEYS = [
  "image_url",
  "cover_image_url",
  "thumbnail_url",
  "icon_url",
  "avatar_url",
  "preview_url",
];

/** 透明底检查用棋盘格背景样式（便于直观辨别透明 PNG/WebP 抠图质量） */
export const CHECKERBOARD_BG_STYLE: CSSProperties = {
  backgroundImage:
    "repeating-conic-gradient(#e2e8f0 0% 25%, #ffffff 0% 50%)",
  backgroundSize: "12px 12px",
  backgroundPosition: "0 0",
};

/** 判断元模型属性名是否为图片 URL 字段（用于自动渲染上传与预览控件） */
export function isImagePropertyName(propName: string): boolean {
  return IMAGE_PROP_NAME_RE.test(propName.trim());
}

/** 判断属性值是否为可直接渲染的图片 URL */
export function isImageUrlValue(value: unknown): value is string {
  if (typeof value !== "string") return false;
  const trimmed = value.trim();
  if (!trimmed) return false;
  if (trimmed.startsWith("/api/media/public/")) return true;
  if (trimmed.startsWith("data:image/")) return true;
  return IMAGE_URL_EXT_RE.test(trimmed);
}

/** 从本体实例属性中提取首个主预览图片 URL */
export function extractPrimaryImageUrl(
  properties?: Record<string, unknown> | null
): string | null {
  if (!properties) return null;
  for (const key of PRIMARY_IMAGE_KEYS) {
    const val = properties[key];
    if (isImageUrlValue(val)) return val.trim();
  }
  for (const [k, val] of Object.entries(properties)) {
    if (isImagePropertyName(k) && isImageUrlValue(val)) {
      return val.trim();
    }
  }
  return null;
}
