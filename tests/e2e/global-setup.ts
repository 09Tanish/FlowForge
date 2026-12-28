import { execFileSync } from "node:child_process";
import { randomBytes } from "node:crypto";
import { resolve } from "node:path";
import { request } from "@playwright/test";
import { API } from "./workflows";

/**
 * Makes an administrator with the command that installations use, and replaces the password, as the
 * API asks for at the first sign-in. Each run has its own, so it can be repeated.
 */
export default async function setup() {
  const name = `e2e-admin-${randomBytes(4).toString("hex")}`;
  const [temporary, password] = [
    randomBytes(18).toString("base64url"),
    randomBytes(18).toString("base64url"),
  ];
  execFileSync(
    "docker",
    ["compose", "exec", "-T", "api", "python", "-m", "flowforge_api", "create-admin", name],
    { cwd: resolve(__dirname, "../.."), input: `${temporary}\n`, stdio: ["pipe", "pipe", "pipe"] },
  );
  const api = await request.newContext();
  const signedIn = await api.post(`${API}/auth/sign-in`, {
    data: { name, password: temporary },
  });
  const { access_token } = await signedIn.json();
  const changed = await api.put(`${API}/auth/password`, {
    headers: { Authorization: `Bearer ${access_token}` },
    data: { current: temporary, new: password },
  });
  if (changed.status() !== 204) throw new Error(`No administrator: HTTP ${changed.status()}`);
  await api.dispose();
  process.env.E2E_ADMIN_NAME = name;
  process.env.E2E_ADMIN_PASSWORD = password;
}
