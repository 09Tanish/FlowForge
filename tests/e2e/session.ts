import { expect, test as base, type APIRequestContext } from "@playwright/test";
import { API } from "./workflows";

export { expect };

export const admin = () => ({
  name: process.env.E2E_ADMIN_NAME!,
  password: process.env.E2E_ADMIN_PASSWORD!,
});

/**
 * Signs in and gives the access token. The cookie stays with `api`: with `page.request`, the page is
 * signed in too. Every test has a session of its own, because the cookie changes with each use.
 */
export async function signIn(api: APIRequestContext, who = admin()) {
  const answer = await api.post(`${API}/auth/sign-in`, { data: who });
  expect(answer.status()).toBe(200);
  return String((await answer.json()).access_token);
}

/** Everything of the interface is checked for what the Content-Security-Policy blocks. */
export const anonymous = base.extend<{ policy: void }>({
  policy: [
    async ({ context }, use) => {
      const blocked: string[] = [];
      context.on("console", (message) => {
        if (message.text().includes("Content Security Policy")) blocked.push(message.text());
      });
      await use();
      expect(blocked).toEqual([]);
    },
    { auto: true },
  ],
});

/** A test whose page and `request` are signed in as the administrator. */
export const test = anonymous.extend({
  page: async ({ page }, use) => {
    await signIn(page.request);
    await use(page);
  },
  request: async ({ playwright }, use) => {
    const first = await playwright.request.newContext();
    const token = await signIn(first);
    await first.dispose();
    const api = await playwright.request.newContext({
      extraHTTPHeaders: { Authorization: `Bearer ${token}` },
    });
    await use(api);
    await api.dispose();
  },
});
