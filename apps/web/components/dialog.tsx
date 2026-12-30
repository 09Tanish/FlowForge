"use client";

import { useEffect, useId, useRef, type ReactNode } from "react";

type Props = {
  title: string;
  onClose: () => void;
  /** While something is being sent, closing would hide the answer. */
  locked?: boolean;
  children: ReactNode;
};

/** Open as long as it is rendered. The browser keeps the focus inside, and Escape closes it. */
export function Dialog({ title, onClose, locked = false, children }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const heading = useId();
  useEffect(() => {
    const element = dialog.current;
    const before = document.activeElement;
    element?.showModal();
    return () => {
      element?.close();
      if (before instanceof HTMLElement) before.focus();
    };
  }, []);
  return (
    <dialog
      ref={dialog}
      aria-labelledby={heading}
      onCancel={(event) => {
        event.preventDefault();
        if (!locked) onClose();
      }}
      className="bg-surface text-ink border-line m-auto max-h-[90dvh] w-[calc(100%-1.5rem)] max-w-lg overflow-auto rounded-lg border p-5 backdrop:bg-black/50"
    >
      <div className="grid gap-4 text-sm">
        <h2 id={heading}>{title}</h2>
        {children}
      </div>
    </dialog>
  );
}
