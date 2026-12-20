/** Shown instead of the app when it cannot know who is signed in. It never carries on without accounts. */
export default function ClosedNotice({ text }: { text: string }) {
  return (
    <main className="min-h-screen flex items-center justify-center px-4">
      <div role="alert" className="w-full max-w-md border border-danger-border bg-danger-bg/30 rounded-lg p-6">
        <p className="font-mono text-sm text-danger tracking-widest mb-2">// NOT AVAILABLE</p>
        <p className="text-danger-soft text-base">{text}</p>
      </div>
    </main>
  );
}
