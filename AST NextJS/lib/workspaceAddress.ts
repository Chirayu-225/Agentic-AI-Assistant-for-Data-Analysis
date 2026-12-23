/**
 * lib/workspaceAddress.ts — the workspace in the address of a page.
 *
 *   /datasets             the personal workspace
 *   /w/<id>/datasets      the same page of a team
 *
 * So two tabs can show two workspaces. The address is only a wish: the backend looks up in every request whether the signed-in
 * person is a member. middleware.ts turns the address into a header for the pages, lib/ask.ts does it for what the browser asks.
 */
export const WORKSPACE_HEADER = "x-workspace";
const ID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** The id, or "" for anything that is none. */
export const workspaceId = (raw: string | null | undefined): string => (raw && ID.test(raw) ? raw.toLowerCase() : "");

export function splitWorkspace(pathname: string): { workspace: string; path: string } {
  const [, w, id, ...rest] = pathname.split("/");
  const workspace = w === "w" ? workspaceId(id) : "";
  return workspace ? { workspace, path: "/" + rest.filter(Boolean).join("/") } : { workspace: "", path: pathname };
}

export const inWorkspace = (workspace: string, path: string): string => (workspace ? `/w/${workspace}${path === "/" ? "" : path}` : path);
