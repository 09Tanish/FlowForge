/** Runs before first paint, so a dark-theme visitor never sees a light flash. */
export const THEME_SCRIPT = `
  let theme;
  try { theme = localStorage.getItem("theme"); } catch {}
  if (theme !== "light" && theme !== "dark")
    theme = matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  document.documentElement.dataset.theme = theme;
`;
