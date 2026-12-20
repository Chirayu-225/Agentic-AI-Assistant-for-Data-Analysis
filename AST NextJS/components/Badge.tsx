/** A small teal claim chip: the header of the workspace and the signed-out page use the same one. */
export default function Badge({ label }: { label: string }) {
  return (
    <span className="inline-flex items-center gap-2 px-3 py-1 rounded-md border border-border
                      bg-panel font-mono text-[13px] text-accent">
      <span className="w-1.5 h-1.5 rounded-full bg-accent inline-block" aria-hidden />
      {label}
    </span>
  );
}
