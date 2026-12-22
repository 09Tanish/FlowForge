"use client";

export default function ErrorPage({ reset }: { error: Error; reset: () => void }) {
  return (
    <div role="alert">
      <h1>This page stopped working</h1>
      <p className="text-muted mt-1 mb-4">Try loading it again. The other pages still work.</p>
      <button
        type="button"
        onClick={reset}
        className="border-line bg-surface rounded-md border px-3 py-1.5 text-sm font-medium"
      >
        Load again
      </button>
    </div>
  );
}
