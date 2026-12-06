/**
 * A small notice shown above an answer when the backend says the backup model produced it
 * (`llmFallbackUsed: true` in the response). The main model was unavailable, so the answer can be slower or
 * less detailed. Renders nothing otherwise.
 */
export default function FallbackNotice({ used, className = "" }: { used?: boolean; className?: string }) {
  if (!used) return null;
  return (
    <p
      role="status"
      className={`font-mono text-[13px] text-action border border-action/40 bg-action/10 rounded-md px-3 py-2 mb-4 ${className}`}
    >
      Answered by the backup model, so this may be slower or less detailed.
    </p>
  );
}
