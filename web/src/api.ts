export class ApiError extends Error {
  code: string;
  status: number;

  constructor(message: string, code: string, status: number) {
    super(message);
    this.code = code;
    this.status = status;
  }
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (init.body && !(init.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const response = await fetch(path, { ...init, headers, credentials: "same-origin" });
  const text = await response.text();
  let data: { message?: string; error?: string } = {};
  if (text) {
    try {
      data = JSON.parse(text) as { message?: string; error?: string };
    } catch {
      data = {};
    }
  }
  if (!response.ok) {
    throw new ApiError(data.message || "请求失败", data.error || "task_failed", response.status);
  }
  return data as T;
}
