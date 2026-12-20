/**
 * lib/hiddenValues.ts — the backend masks personal data as "[REDACTED_EMAIL]" before any text reaches the AI model, and
 * the same masked text is shown with answers. Here the mask becomes words: "[email hidden]".
 */
const KINDS: Record<string, string> = {
  EMAIL: "email", UPI_ID: "UPI ID", CREDIT_CARD: "card number", AADHAAR: "Aadhaar number", SSN: "SSN", PAN: "PAN",
  INDIAN_MOBILE: "mobile number", PHONE: "phone number", NAME: "name",
};

export function showHidden(text: string): string {
  return text.replace(/\[REDACTED_([A-Z_]+)\]/g, (_, kind: string) => `[${KINDS[kind] ?? "personal data"} hidden]`);
}
