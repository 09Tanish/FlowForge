import typescript from "typescript-eslint";

/** The TypeScript rules that apps/web gets through eslint-config-next, without React and Next.js. */
const config = [
  ...typescript.configs.recommended,
  { ignores: ["playwright-report/", "test-results/"] },
];

export default config;
