"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { createContext, useContext, useEffect, type ComponentProps, type ReactNode } from "react";
import type { InvitationToMe, WorkspaceEntry } from "@/lib/teams";
import { inWorkspace, splitWorkspace } from "@/lib/workspaceAddress";

interface Opened {
  id: string; // "" for the personal workspace, as in the address
  team: boolean;
  name: string;
  mayChange: boolean; // for what the page offers. Whether something is allowed is decided by the backend
  all: WorkspaceEntry[];
  invitations: InvitationToMe[];
}

const OpenedContext = createContext<Opened>({ id: "", team: false, name: "Personal", mayChange: true, all: [], invitations: [] });

export const useWorkspace = () => useContext(OpenedContext);

/** Which workspace the pages below show. Going to another one loads the page anew, so nothing of the first stays in memory. */
export function OpenWorkspaceProvider({ value, children }: { value: Opened; children: ReactNode }) {
  const { workspace, path } = splitWorkspace(usePathname());
  useEffect(() => {
    if (splitWorkspace(window.location.pathname).workspace !== value.id) window.location.reload();
  }, [workspace, path, value.id]);
  return <OpenedContext.Provider value={value}>{children}</OpenedContext.Provider>;
}

/** A link to another page of the open workspace. */
export function WorkspaceLink({ href, ...rest }: Omit<ComponentProps<typeof Link>, "href"> & { href: string }) {
  return <Link href={inWorkspace(useWorkspace().id, href)} {...rest} />;
}

/** Over the analysis page of somebody who may only look. */
export function ViewerNotice() {
  const { mayChange, name } = useWorkspace();
  if (mayChange) return null;
  return (
    <p role="note" className="border border-border bg-panel rounded-lg px-4 py-3 mb-6 text-muted text-base">
      You are a viewer in {name}. You can open everything in it, but not add, change or ask. An owner can give you the editor role.
    </p>
  );
}
