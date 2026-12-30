import { execFileSync } from "node:child_process";
import { randomBytes } from "node:crypto";
import { resolve } from "node:path";
import { request } from "@playwright/test";
import { API } from "./workflows";

// The service that the HTTP nodes call: it answers with what it received. It runs inside the API's
// container, so that nothing leaves the machine, and the workers reach it as http://api:9999.
const FIXTURE = `
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

class Echo(BaseHTTPRequestHandler):
    def answer(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        data = json.dumps({
            "items": [{"total": 5}, {"total": 20}],
            "path": self.path,
            "authorization": self.headers.get("Authorization"),
            "received": json.loads(body) if body else None,
        }).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = answer

ThreadingHTTPServer(("0.0.0.0", 9999), Echo).serve_forever()
`;

const inApi = (args: string[], input?: string) =>
  execFileSync("docker", ["compose", "exec", ...args], {
    cwd: resolve(__dirname, "../.."),
    input,
    stdio: ["pipe", "pipe", "pipe"],
  });

/**
 * Starts the fixture. Makes an administrator with the command that installations use, and replaces the password, as the
 * API asks for at the first sign-in. Each run has its own, so it can be repeated.
 */
export default async function setup() {
  const name = `e2e-admin-${randomBytes(4).toString("hex")}`;
  const [temporary, password] = [
    randomBytes(18).toString("base64url"),
    randomBytes(18).toString("base64url"),
  ];
  // A second one, of an earlier run, ends by itself because the port is taken.
  inApi(["-d", "api", "python", "-c", FIXTURE]);
  inApi(["-T", "api", "python", "-m", "flowforge_api", "create-admin", name], `${temporary}\n`);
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
