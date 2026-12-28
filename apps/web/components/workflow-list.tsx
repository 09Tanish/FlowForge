"use client";

import { FORBIDDEN } from "@/lib/explain";
import { useCan } from "@/lib/session";
import { NeedsRole } from "@/components/needs-role";
import { Plus, Workflow } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useId, useState, type FormEvent } from "react";
import { Dialog } from "@/components/dialog";
import { EmptyState } from "@/components/empty-state";
import { LoadState } from "@/components/load-state";
import { Pager, usePages } from "@/components/pager";
import { BUTTON, INPUT, PRIMARY } from "@/components/styles";
import { Cell, Table } from "@/components/table";
import { ApiError, getWorkflows, type WorkflowItem } from "@/lib/api";
import { formatDate } from "@/lib/format";
import { usePolling } from "@/lib/polling";
import { archiveWorkflow, asApiError, createWorkflow, isUncertain } from "@/lib/workflows";

const everyHalfMinute = () => 30_000;

export function WorkflowList() {
  const pages = usePages();
  return (
    <>
      <NeedsRole role="editor" what="Creating and archiving workflows">
        <NewWorkflow />
      </NeedsRole>
      <WorkflowPage key={pages.cursor} pages={pages} />
    </>
  );
}

function describe(workflow: WorkflowItem): string {
  if (workflow.archived_at) return "Archived";
  return workflow.latest_version === null ? "Draft only" : "Published";
}

function WorkflowPage({ pages }: { pages: ReturnType<typeof usePages> }) {
  const { cursor } = pages;
  const canEdit = useCan("editor");
  const polled = usePolling(
    useCallback(() => getWorkflows(cursor), [cursor]),
    everyHalfMinute,
  );
  return (
    <LoadState polled={polled} what="The workflows">
      {({ items, next_cursor }) =>
        items.length === 0 && pages.number === 1 ? (
          <EmptyState icon={Workflow} title="No workflows yet">
            {canEdit
              ? "Give your first one a name above. It opens in the builder."
              : "Nobody has created one yet."}
          </EmptyState>
        ) : (
          <>
            <Table
              label="Workflows"
              columns={[
                "Name",
                "Status",
                "Published version",
                "Draft revision",
                "Last updated",
                "Actions",
              ]}
            >
              {items.map((workflow) => (
                <tr key={workflow.id}>
                  <Cell name="Name" main>
                    <Link href={`/workflows/${workflow.id}`} className="text-accent underline">
                      {workflow.name}
                    </Link>
                  </Cell>
                  <Cell name="Status">{describe(workflow)}</Cell>
                  <Cell name="Published version">{workflow.latest_version ?? "None"}</Cell>
                  <Cell name="Draft revision">{workflow.revision}</Cell>
                  <Cell name="Last updated">{formatDate(workflow.updated_at)}</Cell>
                  <Cell name="Actions">
                    {workflow.archived_at || !canEdit ? (
                      "–"
                    ) : (
                      <Archive workflow={workflow} done={polled.refresh} />
                    )}
                  </Cell>
                </tr>
              ))}
            </Table>
            <Pager pages={pages} next={next_cursor} label="Pages of workflows" />
          </>
        )
      }
    </LoadState>
  );
}

function NewWorkflow() {
  const router = useRouter();
  const [name, setName] = useState("");
  const [state, setState] = useState<"idle" | "sending" | ApiError>("idle");
  const id = useId();
  const create = async (event: FormEvent) => {
    event.preventDefault();
    setState("sending");
    try {
      const workflow = await createWorkflow(name.trim());
      router.push(`/workflows/${workflow.id}`);
    } catch (error) {
      setState(asApiError(error));
    }
  };
  return (
    <form onSubmit={(event) => void create(event)} className="grid gap-2">
      <label htmlFor={id} className="text-muted text-sm">
        Name of a new workflow
      </label>
      <div className="flex flex-wrap gap-2">
        <input
          id={id}
          value={name}
          maxLength={200}
          onChange={(event) => setName(event.target.value)}
          className={`${INPUT} max-w-sm flex-1`}
        />
        <button type="submit" disabled={!name.trim() || state === "sending"} className={PRIMARY}>
          <Plus aria-hidden className="size-4" />
          {state === "sending" ? "Creating" : "New workflow"}
        </button>
      </div>
      {state instanceof ApiError && (
        <p role="alert" className="border-bad border-l-2 pl-3 text-sm">
          {isUncertain(state)
            ? "The API didn't confirm it. Look in the list before trying again."
            : state.code === "forbidden"
              ? FORBIDDEN
              : "The API refused this name."}
        </p>
      )}
    </form>
  );
}

function Archive({ workflow, done }: { workflow: WorkflowItem; done: () => void }) {
  const [open, setOpen] = useState(false);
  const [state, setState] = useState<"idle" | "sending" | ApiError>("idle");
  const archive = async () => {
    setState("sending");
    try {
      await archiveWorkflow(workflow.id, workflow.revision);
      setOpen(false);
    } catch (error) {
      setState(asApiError(error));
    }
    done();
  };
  return (
    <>
      <button
        type="button"
        onClick={() => {
          setState("idle");
          setOpen(true);
        }}
        className={BUTTON}
        aria-label={`Archive ${workflow.name}`}
      >
        Archive
      </button>
      {open && (
        <Dialog
          title={`Archive ${workflow.name}?`}
          onClose={() => setOpen(false)}
          locked={state === "sending"}
        >
          <p>
            Its versions and executions are kept, but it can&apos;t be changed, published or run any
            more. This can&apos;t be undone here.
          </p>
          {state instanceof ApiError && (
            <p role="alert" className="border-bad border-l-2 pl-3">
              {state.status === 412
                ? "It has changed in the meantime. The list is loaded again: check, then try again."
                : state.code === "forbidden"
                  ? FORBIDDEN
                  : "It isn't certain whether it was archived. Check the list."}
            </p>
          )}
          <div className="flex gap-3">
            <button
              type="button"
              className={PRIMARY}
              disabled={state === "sending"}
              onClick={() => void archive()}
            >
              Archive the workflow
            </button>
            <button type="button" className={BUTTON} onClick={() => setOpen(false)}>
              Keep it
            </button>
          </div>
        </Dialog>
      )}
    </>
  );
}
