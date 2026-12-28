"use client";

import { Copy } from "lucide-react";
import { useState } from "react";
import { Dialog } from "@/components/dialog";
import { Field } from "@/components/password-form";
import { BUTTON, PRIMARY } from "@/components/styles";

/** A secret or an address with a button that copies it. */
export function CopyField({ label, value }: { label: string; value: string }) {
  const [said, setSaid] = useState("");
  const copy = () =>
    // Without HTTPS or localhost there is no clipboard, and the field can still be selected.
    Promise.resolve()
      .then(() => navigator.clipboard.writeText(value))
      .then(
        () => setSaid("Copied."),
        () => setSaid("Copying failed. Select the text and copy it."),
      );
  return (
    <div className="grid gap-1">
      <Field
        label={label}
        readOnly
        value={value}
        autoComplete="off"
        onFocus={(event) => event.target.select()}
      />
      <div className="flex flex-wrap items-center gap-3">
        <button type="button" className={BUTTON} onClick={() => void copy()}>
          <Copy aria-hidden className="size-4" />
          Copy
          <span className="sr-only"> {label.toLowerCase()}</span>
        </button>
        <span role="status" className="text-muted">
          {said}
        </span>
      </div>
    </div>
  );
}

/** The only time the secret is shown. Escape doesn't close it, so it isn't lost by accident. */
export function WebhookSecret({
  address,
  secret,
  close,
}: {
  address: string;
  secret: string;
  close: () => void;
}) {
  return (
    <Dialog title="The signing secret" onClose={close} locked>
      <p className="border-wait border-l-2 pl-3">
        Copy it now. It is not shown again. If it is lost, make a new one.
      </p>
      <CopyField label="Secret" value={secret} />
      <CopyField label="Address" value={address} />
      <button type="button" className={PRIMARY} onClick={close}>
        I have stored it
      </button>
    </Dialog>
  );
}
