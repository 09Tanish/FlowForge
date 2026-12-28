"use client";

import { useCallback, useState } from "react";
import { Dialog } from "@/components/dialog";
import { LoadState } from "@/components/load-state";
import { Pager, usePages } from "@/components/pager";
import { BUTTON } from "@/components/styles";
import type { Definition } from "@/lib/definition";
import { formatDate } from "@/lib/format";
import { usePolling } from "@/lib/polling";
import { getVersion, getVersions } from "@/lib/workflows";

export type Viewed = { version: number; doc: Definition };
type Props = { workflowId: string; close: () => void; open: (version: Viewed) => void };

export function Versions(props: Props) {
  const pages = usePages();
  return (
    <Dialog title="Published versions" onClose={props.close}>
      <VersionPage key={pages.cursor} pages={pages} {...props} />
      <button type="button" className={`${BUTTON} justify-self-start`} onClick={props.close}>
        Close
      </button>
    </Dialog>
  );
}

const never = () => null;

function VersionPage({ workflowId, open, pages }: Props & { pages: ReturnType<typeof usePages> }) {
  const { cursor } = pages;
  const [failed, setFailed] = useState(false);
  const polled = usePolling(
    useCallback(() => getVersions(workflowId, cursor), [workflowId, cursor]),
    never,
  );
  const show = async (version: number) => {
    setFailed(false);
    try {
      const found = await getVersion(workflowId, version);
      open({ version, doc: found.definition });
    } catch {
      setFailed(true);
    }
  };
  return (
    <LoadState polled={polled} what="The versions">
      {({ items, next_cursor }) =>
        items.length === 0 ? (
          <p>Nothing is published yet.</p>
        ) : (
          <>
            {failed && <p role="alert">That version can&apos;t be loaded. Try again.</p>}
            <ul className="divide-line divide-y">
              {items.map((item) => (
                <li key={item.version} className="flex flex-wrap items-center gap-3 py-2">
                  <span className="font-semibold">Version {item.version}</span>
                  <span className="text-muted flex-1">{formatDate(item.published_at)}</span>
                  <button type="button" className={BUTTON} onClick={() => void show(item.version)}>
                    Open version {item.version}
                  </button>
                </li>
              ))}
            </ul>
            <Pager pages={pages} next={next_cursor} label="Pages of versions" />
          </>
        )
      }
    </LoadState>
  );
}
