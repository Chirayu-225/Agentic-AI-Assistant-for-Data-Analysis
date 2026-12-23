/** Shown instead of the app when it cannot know who is signed in. It never carries on without accounts. */
export default function ClosedNotice({ text, link }: { text: string; link?: { href: string; label: string } }) {
  return (
    <main className="min-h-screen flex items-center justify-center px-4">
      <div role="alert" className="w-full max-w-md border border-danger-border bg-danger-bg/30 rounded-lg p-6">
        <p className="font-mono text-sm text-danger tracking-widest mb-2">// NOT AVAILABLE</p>
        <p className="text-danger-soft text-base">{text}</p>
        {link && (
          // A whole new page: this one belongs to a workspace that is closed.
          <a href={link.href} className="inline-block mt-4 font-mono text-sm text-accent hover:underline">
            {link.label}
          </a>
        )}
      </div>
    </main>
  );
}
