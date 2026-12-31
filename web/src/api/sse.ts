import { ApiError, getStoredToken } from "./client";

export interface SseEvent {
  event: string;
  data: Record<string, unknown>;
}

/**
 * 基于 fetch + ReadableStream 的 POST SSE 流式消费器：
 * - 自动携带 Authorization Bearer JWT
 * - 正确处理跨 chunk 拆包与 UTF-8 多字节字符
 * - 支持 AbortSignal 主动中断
 */
export async function streamSsePost(
  url: string,
  body: unknown,
  onEvent: (evt: SseEvent) => void,
  signal?: AbortSignal
): Promise<void> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    Accept: "text/event-stream",
  };
  const token = getStoredToken();
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }

  const resp = await fetch(url, {
    method: "POST",
    headers,
    body: JSON.stringify(body),
    signal,
  });

  if (!resp.ok) {
    const errText = await resp.text();
    let message = `流式请求失败 (HTTP ${resp.status})`;
    try {
      const parsed = JSON.parse(errText);
      if (parsed?.message) message = parsed.message;
    } catch {
      if (errText) message = errText.slice(0, 200);
    }
    throw new ApiError(message, resp.status, resp.status);
  }

  if (!resp.body) {
    throw new ApiError("服务端未返回可读流", -1, resp.status);
  }

  const reader = resp.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  const flushBlock = (block: string) => {
    const lines = block.split(/\r?\n/);
    let eventName = "message";
    const dataLines: string[] = [];

    for (const line of lines) {
      if (!line || line.startsWith(":")) continue;
      if (line.startsWith("event:")) {
        eventName = line.slice(6).trim();
      } else if (line.startsWith("data:")) {
        dataLines.push(line.slice(5).trim());
      }
    }

    if (dataLines.length === 0) return;
    const rawData = dataLines.join("\n");
    try {
      const parsed = JSON.parse(rawData) as Record<string, unknown>;
      onEvent({ event: eventName, data: parsed });
    } catch {
      onEvent({ event: eventName, data: { raw: rawData } });
    }
  };

  while (true) {
    const { done, value } = await reader.read();
    if (done) {
      buffer += decoder.decode();
      break;
    }
    buffer += decoder.decode(value, { stream: true });

    const parts = buffer.split(/\r?\n\r?\n/);
    buffer = parts.pop() ?? "";
    for (const part of parts) {
      if (part.trim()) flushBlock(part);
    }
  }

  if (buffer.trim()) {
    flushBlock(buffer);
  }
}
