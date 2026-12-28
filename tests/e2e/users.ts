import { randomUUID } from "node:crypto";
import { expect, type APIRequestContext } from "@playwright/test";
import { API } from "./workflows";

export const PASSWORD = "a long enough e2e passphrase";
export const unique = (role: string) => `e2e-${role}-${randomUUID().slice(0, 8)}`;

/** A user who has chosen their own password already, unless `temporary`. */
export async function createUser(api: APIRequestContext, role: string, temporary = false) {
  const name = unique(role);
  const first = `${PASSWORD} first`;
  const created = await api.post(`${API}/users`, { data: { name, role, password: first } });
  expect(created.status()).toBe(201);
  const { id } = await created.json();
  if (temporary) return { id: String(id), name, password: first };
  const other = await (await fetch(`${API}/auth/sign-in`, post({ name, password: first }))).json();
  const changed = await fetch(`${API}/auth/password`, {
    ...post({ current: first, new: PASSWORD }),
    method: "PUT",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${other.access_token}`,
    },
  });
  expect(changed.status).toBe(204);
  return { id: String(id), name, password: PASSWORD };
}
export const post = (body: object) => ({
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});
