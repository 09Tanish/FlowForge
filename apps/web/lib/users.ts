/** Users and the audit log, for administrators: docs/api/auth.md */

import {
  isBoolean,
  isNumber,
  isObject,
  isRole,
  isString,
  orNull,
  page,
  pageOf,
  request,
  shape,
  type Page,
  type Role,
} from "@/lib/api";

export type User = {
  id: string;
  name: string;
  role: Role;
  must_change_password: boolean;
  disabled_at: string | null;
  signed_in_at: string | null;
  created_at: string;
};
export type AuditEntry = {
  id: number;
  at: string;
  user_id: string | null;
  user_name: string | null;
  action: string;
  target_id: string | null;
  about: Record<string, unknown> | null;
  request_id: string | null;
};

const isUser = shape<User>({
  id: isString,
  name: isString,
  role: isRole,
  must_change_password: isBoolean,
  disabled_at: orNull(isString),
  signed_in_at: orNull(isString),
  created_at: isString,
});
const isEntry = shape<AuditEntry>({
  id: isNumber,
  at: isString,
  user_id: orNull(isString),
  user_name: orNull(isString),
  action: isString,
  target_id: orNull(isString),
  about: orNull((value): value is Record<string, unknown> => isObject(value)),
  request_id: orNull(isString),
});

const JSON_BODY = { "Content-Type": "application/json" };

export const getUsers = (cursor: string | null, limit = 20) =>
  request(page("/users", limit, cursor), pageOf(isUser));
/** For choices and names. */
export const getAllUsers = async () => {
  const all: User[] = [];
  let cursor: string | null = null;
  // shortcut: the first 500 users. Search when somebody has more.
  for (let number = 0; number < 5; number += 1) {
    const found: Page<User> = await getUsers(cursor, 100);
    all.push(...found.items);
    cursor = found.next_cursor;
    if (!cursor) break;
  }
  return all;
};
export const createUser = (name: string, role: Role, password: string) =>
  request("/users", isUser, {
    method: "POST",
    headers: JSON_BODY,
    body: JSON.stringify({ name, role, password }),
    acceptedStatuses: [201],
  });
export const changeUser = (
  id: string,
  change: { role?: Role; disabled?: boolean; password?: string },
) =>
  request(`/users/${encodeURIComponent(id)}`, isUser, {
    method: "PATCH",
    headers: JSON_BODY,
    body: JSON.stringify(change),
  });
export const getAudit = (cursor: string | null, userId: string, targetId: string) =>
  request(
    `${page("/audit", 50, cursor)}&${new URLSearchParams({
      ...(userId ? { user_id: userId } : {}),
      ...(targetId ? { target_id: targetId } : {}),
    })}`.replace(/&$/, ""),
    pageOf(isEntry),
  );
