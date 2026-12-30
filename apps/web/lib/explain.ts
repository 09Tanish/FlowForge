import type { ApiError } from "@/lib/api";
import { isUncertain } from "@/lib/workflows";

/** Why a change of a user or a password didn't happen. `what` is such as "it was saved". */
export function explain(error: ApiError, what: string): string {
  if (error.code === "forbidden") return FORBIDDEN;
  // Before the check for uncertain answers: this 503 says that nothing was done.
  if (error.code === "credentials_not_configured") return NOT_CONFIGURED;
  if (error.code === "too_many_requests") return `Too many attempts. ${waiting(error)}`;
  if (isUncertain(error)) return `No usable answer arrived, so it isn't certain whether ${what}.`;
  if (error.fields) {
    return `Not accepted: ${error.fields.map((field) => field.replace(/^body\./, "")).join("; ")}`;
  }
  // Such as name_taken, last_administrator and weak_password: the API says it in a sentence.
  return error.said ?? `The API refused it: ${error.code ?? `HTTP ${error.status}`}.`;
}

export function waiting({ retryAfter }: ApiError): string {
  if (!retryAfter) return "Try again later.";
  const minutes = Math.ceil(retryAfter / 60);
  const [amount, unit] = retryAfter > 90 ? [minutes, "minute"] : [retryAfter, "second"];
  return `Try again in ${amount} ${unit}${amount === 1 ? "" : "s"}.`;
}

export const FORBIDDEN = "Your role doesn't allow this. Nothing was changed.";
export const NOT_CONFIGURED =
  "Credentials and webhooks are switched off. Set CREDENTIALS_KEY for the API and the workers, " +
  "then restart them: docs/api/credentials.md says how to make a key.";
