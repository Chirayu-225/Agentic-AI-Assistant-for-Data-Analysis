/**
 * lib/ask.ts — every request the pages make to this app. Like fetch(), for the workspace in the address of the page.
 */
import { splitWorkspace, WORKSPACE_HEADER } from "@/lib/workspaceAddress";

export function ask(path: string, init: RequestInit = {}): Promise<Response> {
  const { workspace } = splitWorkspace(window.location.pathname);
  if (!workspace) return fetch(path, init);
  const headers = new Headers(init.headers);
  headers.set(WORKSPACE_HEADER, workspace);
  return fetch(path, { ...init, headers });
}
