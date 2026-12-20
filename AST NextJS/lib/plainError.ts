/**
 * lib/plainError.ts — what the user reads when a request fails in the browser. Messages this app wrote itself are kept;
 * the browser's own ("Failed to fetch", "Unexpected token '<'...") are replaced and logged to the console.
 */
export const UNREACHABLE = "The app could not be reached. Check your connection and try again.";

export function plainError(err: unknown): string {
  const name = (err as Error)?.name ?? "";
  if (name === "Error" && (err as Error).message) return (err as Error).message;
  console.error(err);
  return UNREACHABLE;
}
