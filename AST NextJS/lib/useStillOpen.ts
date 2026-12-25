import { useCallback, useRef } from "react";

/**
 * Whether the page still shows what a question was asked about. An answer can take a minute, and meanwhile another file may be opened:
 * then the answer is not for this page any more (it stays in the History).
 *
 *   const asking = useStillOpen(file);
 *   const still = asking();              // when the question is sent
 *   if (still()) setResult(answer);      // when the answer is there
 */
export function useStillOpen(what: unknown): () => () => boolean {
  const now = useRef(what);
  now.current = what;
  return useCallback(() => {
    const then = now.current;
    return () => now.current === then;
  }, []);
}
