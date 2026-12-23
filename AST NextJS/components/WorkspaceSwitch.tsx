"use client";

import { useEffect, useRef, useState } from "react";
import { useWorkspace, WorkspaceLink } from "@/components/OpenWorkspace";
import { inWorkspace } from "@/lib/workspaceAddress";

/** The open workspace, top right, with the others under it. */
export default function WorkspaceSwitch() {
  const now = useWorkspace();
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const outside = (e: MouseEvent) => !box.current?.contains(e.target as Node) && setOpen(false);
    const escape = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", outside);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("mousedown", outside);
      document.removeEventListener("keydown", escape);
    };
  }, [open]);

  if (now.all.length === 0) return null;
  const item = "block w-full text-left px-4 py-2 font-mono text-sm hover:text-accent hover:bg-accent/10";
  return (
    <div ref={box} className="relative">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={`Workspace: ${now.name}`}
        className={`inline-flex items-center gap-2 px-3 py-1.5 rounded-md border bg-panel font-mono text-sm transition-colors
                    hover:text-accent hover:border-accent/60 ${now.team ? "border-accent/60 text-accent" : "border-border text-muted"}`}
      >
        <span className="truncate max-w-[12rem]">{now.name}</span>
        <span aria-hidden>{open ? "▴" : "▾"}</span>
      </button>
      {open && (
        <div role="menu" className="absolute right-0 mt-2 w-64 max-h-96 overflow-y-auto border border-border rounded-md bg-panel py-1 z-20 shadow-lg">
          {now.all.map((w) => {
            const id = w.kind === "team" ? w.id : "";
            return (
              // An ordinary link and not a Link: a whole new page, so nothing of this workspace is taken along.
              <a key={w.id} role="menuitem" href={inWorkspace(id, "/")} aria-current={id === now.id ? "true" : undefined} className={`${item} text-text`}>
                <span className="block truncate" title={w.name}>
                  {id === now.id ? "✓ " : ""}
                  {w.name}
                </span>
                <span className="block text-[13px] text-muted">{w.kind === "personal" ? "only you" : w.role}</span>
              </a>
            );
          })}
          <WorkspaceLink role="menuitem" href="/team" onClick={() => setOpen(false)} className={`${item} border-t border-border text-text`}>
            {now.team ? "Members and teams" : "Create a team"}
          </WorkspaceLink>
        </div>
      )}
    </div>
  );
}
