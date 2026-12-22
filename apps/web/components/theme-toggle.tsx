"use client";

import { SunMoon } from "lucide-react";

function toggle() {
  const root = document.documentElement;
  const theme = root.dataset.theme === "dark" ? "light" : "dark";
  root.dataset.theme = theme;
  try {
    localStorage.setItem("theme", theme);
  } catch {
    // Storage can be blocked. The choice then lasts until the page reloads.
  }
}

export function ThemeToggle() {
  return (
    <button
      type="button"
      onClick={toggle}
      aria-label="Switch between light and dark theme"
      title="Switch between light and dark theme"
      className="hover:bg-canvas rounded-md p-2"
    >
      <SunMoon aria-hidden className="size-5" />
    </button>
  );
}
