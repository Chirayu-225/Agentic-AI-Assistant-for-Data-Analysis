/**
 * lib/askBi.ts — one request to /api/bi from a page: the answer, or an error with a sentence for the user.
 */
import { ask } from "@/lib/ask";
import type { Answer } from "@/lib/bi";

export async function askBi<T>(path: string, method: "GET" | "POST" | "PATCH" = "GET", body?: object): Promise<T> {
  const res = await ask(`/api/bi/${path}`, {
    method,
    cache: "no-store",
    ...(body ? { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {}),
  });
  const data = (await res.json()) as Answer;
  if (!res.ok || !data.success) throw new Error(data.error ?? "That did not work. Please try again.");
  return data as T;
}
