import type { ApiError } from "@/lib/api";
import { isUncertain } from "@/lib/workflows";

/** Why a change of a user or a password didn't happen. `what` is such as "it was saved". */
export function explain(error: ApiError, what: string): string {
  if (error.code === "forbidden") return FORBIDDEN;
  if (error.code === "too_many_requests") return `Too many attempts. ${waiting(error)}`;
  if (isUncertain(error)) return `No usable answer arrived, so it isn't certain whether ${what}.`;
  if (error.code === "invalid_request") {
    return "A name has 2 to 64 of these characters: a-z 0-9 . _ @ + -";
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
