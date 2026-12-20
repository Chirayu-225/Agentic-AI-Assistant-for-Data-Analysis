import type { SavedMark } from "@/lib/pythonClient";

/** Says it when an answer could not be saved. The answer itself is shown either way. Renders nothing when it was. */
export default function SaveNote({ saved, className = "" }: { saved?: SavedMark; className?: string }) {
  if (!saved?.note) return null;
  return (
    <p role="status" className={`font-mono text-[13px] text-warn border border-warn-border bg-warn-bg/20 rounded-md px-3 py-2 ${className}`}>
      {saved.note}
    </p>
  );
}
