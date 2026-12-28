"use client";

import { ReactFlowProvider } from "@xyflow/react";
import { useCallback, useMemo, useState } from "react";
import { Canvas, NOTHING, type Selection } from "@/components/builder/canvas";
import { LoadState } from "@/components/load-state";
import { RunStateLabel } from "@/components/run-state";
import { StepRow } from "@/components/step-row";
import { getSteps, type Page, type Step } from "@/lib/api";
import { layout } from "@/lib/definition";
import { plural } from "@/lib/format";
import { usePolling } from "@/lib/polling";
import { getNodeTypes, getVersion } from "@/lib/workflows";

const never = () => null;
const MAX_FAILED_SHOWN = 20;

async function allSteps(id: string): Promise<Step[]> {
  const all: Step[] = [];
  let cursor: string | null = null;
  do {
    const page: Page<Step> = await getSteps(id, cursor, 100);
    all.push(...page.items);
    cursor = page.next_cursor;
  } while (cursor);
  return all;
}

/** A large run is asked for less often, because it takes several requests. */
const whileRunning = (steps: Step[]) => 2_000 + steps.length * 3;

type Props = { runId: string; workflowId: string; version: number; active: boolean };

/** The executed version with the state of every step. */
export function RunGraph({ runId, workflowId, version, active }: Props) {
  const definition = usePolling(
    useCallback(async () => {
      const [found, types] = await Promise.all([getVersion(workflowId, version), getNodeTypes()]);
      return { doc: layout(found.definition), types: types.items };
    }, [workflowId, version]),
    never,
  );
  // When the run ends, the other function makes it load the final states once more.
  const steps = usePolling(
    useCallback(() => allSteps(runId), [runId]),
    active ? whileRunning : never,
  );
  const [selection, setSelection] = useState<Selection>(NOTHING);
  const states = useMemo(
    () => new Map(steps.data?.map((step) => [step.node_id, step.state])),
    [steps.data],
  );
  const failed = steps.data?.filter((step) => step.state === "failed") ?? [];
  const chosen = steps.data?.find((step) => step.node_id === selection.nodes.at(-1));
  return (
    <section aria-labelledby="graph" className="grid gap-3">
      <div>
        <h2 id="graph">Graph</h2>
        <p className="text-muted mt-1 text-sm">
          Version {version} as it was executed. Select a node to see its data.
        </p>
      </div>
      <LoadState polled={definition} what="The graph">
        {({ doc, types }) => (
          <LoadState polled={steps} what="The state of the steps">
            {() => (
              <ReactFlowProvider>
                <Canvas
                  label="Graph of the execution"
                  className="h-[min(28rem,65dvh)]"
                  doc={doc}
                  types={types}
                  states={states}
                  selection={selection}
                  onSelect={setSelection}
                />
              </ReactFlowProvider>
            )}
          </LoadState>
        )}
      </LoadState>
      {failed.length > 0 && (
        <div>
          <h3 className="text-bad text-sm font-semibold">{plural(failed.length, "failed step")}</h3>
          <ul
            aria-label="Failed steps"
            className="border-bad bg-surface divide-line mt-1 divide-y rounded-lg border text-sm"
          >
            {failed.slice(0, MAX_FAILED_SHOWN).map((step) => (
              <li key={step.node_id}>
                <button
                  type="button"
                  onClick={() => setSelection({ nodes: [step.node_id], edges: [] })}
                  className="flex w-full flex-wrap items-center gap-x-3 gap-y-1 p-3 text-left"
                >
                  <RunStateLabel state="failed" />
                  <span className="min-w-0 [overflow-wrap:anywhere]">
                    {step.name}: {step.last_attempt?.error?.message ?? "No message was saved."}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
      {chosen && (
        <ul aria-label="Selected step" className="border-line bg-surface rounded-lg border">
          <StepRow key={chosen.node_id} id={runId} step={chosen} />
        </ul>
      )}
    </section>
  );
}
