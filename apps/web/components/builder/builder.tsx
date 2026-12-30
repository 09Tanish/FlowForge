"use client";

import { FORBIDDEN } from "@/lib/explain";
import { useCan } from "@/lib/session";
import { ReactFlowProvider, useReactFlow } from "@xyflow/react";
import {
  CalendarClock,
  CircleCheck,
  History as HistoryIcon,
  PanelRight,
  Play,
  Plus,
  Redo2,
  Save,
  Undo2,
  Upload,
  Webhook as WebhookIcon,
  X,
} from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Canvas, NOTHING, type Marks, type Selection } from "@/components/builder/canvas";
import { Conflict } from "@/components/builder/conflict";
import { Library } from "@/components/builder/library";
import { Panel } from "@/components/builder/panel";
import { Versions, type Viewed } from "@/components/builder/versions";
import { Dialog } from "@/components/dialog";
import { LoadState } from "@/components/load-state";
import { RunButton } from "@/components/run-dialog";
import { BUTTON, PRIMARY } from "@/components/styles";
import { ApiError, type Issue } from "@/lib/api";
import * as model from "@/lib/definition";
import type { Definition, NodeType } from "@/lib/definition";
import { plural } from "@/lib/format";
import { usePolling } from "@/lib/polling";
import {
  asApiError,
  getNodeTypes,
  getWorkflow,
  isUncertain,
  publishDraft,
  updateDraft,
  validateDraft,
  type Workflow,
} from "@/lib/workflows";

const never = () => null;

export function Builder({ id }: { id: string }) {
  const polled = usePolling(
    useCallback(async () => {
      const [workflow, types] = await Promise.all([getWorkflow(id), getNodeTypes()]);
      return { workflow, types: types.items };
    }, [id]),
    never,
  );
  if (!polled.data && (polled.error?.status === 404 || polled.error?.status === 422)) {
    return (
      <div>
        <h1>There is no workflow with this ID</h1>
        <Link href="/workflows" className="text-accent text-sm underline">
          All workflows
        </Link>
      </div>
    );
  }
  return (
    <LoadState polled={polled} what="The workflow">
      {({ workflow, types }) => (
        <ReactFlowProvider>
          <Editor initial={workflow} types={types} />
        </ReactFlowProvider>
      )}
    </LoadState>
  );
}

/** The saved workflow, with a position for every node. */
const adopt = (workflow: Workflow): Workflow => ({
  ...workflow,
  draft: model.layout(workflow.draft),
});

type Issues = { list: Issue[]; of: Definition; title: string };
type Problem = { text: string; issues?: Issue[] };

function describeProblem(error: ApiError, what: string): Problem {
  if (isUncertain(error)) {
    return {
      text: `No usable answer arrived, so it isn't certain whether ${what}. Your changes are still here. Try again.`,
    };
  }
  if (error.code === "forbidden") return { text: FORBIDDEN };
  if (error.code === "workflow_archived") return { text: "This workflow has been archived." };
  return {
    text: `The API refused it: ${error.code ?? `HTTP ${error.status}`}. Your changes are still here.`,
    issues: error.issues,
  };
}

function Editor({ initial, types }: { initial: Workflow; types: NodeType[] }) {
  const [saved, setSaved] = useState(() => adopt(initial));
  const [history, setHistory] = useState(() => model.start(saved.draft));
  const [selection, setSelection] = useState<Selection>(NOTHING);
  const [viewed, setViewed] = useState<Viewed | null>(null);
  const [issues, setIssues] = useState<Issues | null>(null);
  const [problem, setProblem] = useState<Problem | null>(null);
  const [conflict, setConflict] = useState<Workflow | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [message, setMessage] = useState("");
  const [sheet, setSheet] = useState<"library" | "panel" | null>(null);
  const [dialog, setDialog] = useState<"history" | "copy" | null>(null);
  const [unreadable, setUnreadable] = useState<string[]>([]);
  const area = useRef<HTMLDivElement>(null);
  const flow = useReactFlow();

  const doc = history.present;
  const shown = viewed?.doc ?? doc;
  const archived = saved.archived_at !== null;
  const canEdit = useCan("editor");
  const canRun = useCan("operator");
  const readOnly = archived || viewed !== null || !canEdit;
  const dirty = useMemo(
    () => Object.keys(model.changes(saved.draft, doc)).length > 0,
    [saved.draft, doc],
  );
  const unsafe = useMemo(() => model.hasUnsafeNumbers(initial.draft), [initial.draft]);
  // Only a field of the selected node can be unreadable: another one has given its text up.
  const blocked = unreadable.length > 0 && selection.nodes.length === 1;

  const change = useCallback(
    (next: Definition, key?: string) => {
      if (readOnly) return;
      setHistory((now) => model.commit(now, next, key));
    },
    [readOnly],
  );
  const select = useCallback((next: Selection) => {
    setSelection(next);
    setUnreadable([]);
  }, []);
  const onUnreadable = useCallback((field: string, is: boolean) => {
    setUnreadable((all) => [...all.filter((f) => f !== field), ...(is ? [field] : [])]);
  }, []);

  const connect = (wanted: model.Connection) => {
    const reason = model.connectionProblem(doc, types, wanted);
    if (reason) return setMessage(reason);
    change(model.connect(doc, wanted));
    setMessage("Connected.");
  };
  const remove = () => {
    if (readOnly || (!selection.nodes.length && !selection.edges.length)) return;
    change(model.remove(doc, new Set(selection.nodes), new Set(selection.edges)));
    select(NOTHING);
    setMessage("Deleted. Undo brings it back.");
  };
  const add = (type: NodeType, at?: { clientX: number; clientY: number }) => {
    const box = area.current?.getBoundingClientRect();
    const centre = flow.screenToFlowPosition({
      x: (box?.left ?? 0) + (box?.width ?? 0) / 2,
      y: (box?.top ?? 0) + (box?.height ?? 0) / 2,
    });
    // Without a pointer: to the right of the selected node, or of the last one added.
    const chosen = doc.nodes.find((node) => node.id === selection.nodes.at(-1));
    const after = chosen ?? doc.nodes.at(-1);
    const previous = after && model.positionOf(after);
    const wanted = at
      ? flow.screenToFlowPosition({ x: at.clientX, y: at.clientY })
      : previous
        ? { x: previous.x + model.COLUMN, y: previous.y }
        : { x: centre.x - 104, y: centre.y - 40 };
    const position = { x: Math.round(wanted.x / 20) * 20, y: Math.round(wanted.y / 20) * 20 };
    // Not on top of another node.
    const taken = () =>
      doc.nodes.some((node) => {
        const other = model.positionOf(node);
        return (
          other && Math.abs(other.x - position.x) < 240 && Math.abs(other.y - position.y) < 140
        );
      });
    while (!at && taken()) position.y += model.ROW;
    if (!at && previous) {
      void flow.setCenter(position.x + 104, position.y + 40, { zoom: flow.getZoom() });
    }
    const added = model.addNode(doc, type, position);
    change(added.doc);
    select({ nodes: [added.id], edges: [] });
    setSheet(null);
    setMessage(`${type.title} added and selected.`);
  };

  /** Returns what is saved now, or null if the draft couldn't be saved. */
  const save = async (): Promise<Workflow | null> => {
    setProblem(null);
    if (!dirty) return saved;
    const sent = doc;
    const done = (workflow: Workflow) => {
      const next = adopt(workflow);
      setSaved(next);
      setHistory((now) =>
        now.present === sent ? { ...now, present: next.draft, key: undefined } : now,
      );
      setMessage("Saved.");
      return next;
    };
    try {
      return done(await updateDraft(saved.id, saved.revision, model.changes(saved.draft, sent)));
    } catch (error) {
      const failed = asApiError(error);
      if (failed.status !== 412) {
        setProblem(describeProblem(failed, "it was saved"));
        return null;
      }
      try {
        const other = await getWorkflow(saved.id);
        // Such as after an answer that got lost: what is there is what was meant to be saved.
        const same = Object.keys(model.changes(adopt(other).draft, sent)).length === 0;
        if (same) return done(other);
        setConflict(other);
      } catch (second) {
        setProblem(describeProblem(asApiError(second), "it was saved"));
      }
      return null;
    }
  };

  const run = async (what: string, action: (workflow: Workflow) => Promise<void>) => {
    setBusy(what);
    const workflow = await save();
    if (workflow) {
      try {
        await action(workflow);
      } catch (error) {
        const failed = asApiError(error);
        if (failed.status === 412) {
          setProblem({
            text: "The workflow has changed in the meantime. Save a change to compare both.",
          });
        } else if (failed.code === "invalid_workflow" && failed.issues) {
          setIssues({ list: failed.issues, of: workflow.draft, title: "Not published" });
          setMessage("Not published. The problems are listed below the graph.");
        } else setProblem(describeProblem(failed, `it was ${what}`));
      }
    }
    setBusy(null);
  };
  const check = () =>
    run("checked", async (workflow) => {
      const { is_valid, issues: list } = await validateDraft(workflow.id);
      const title = is_valid ? "Ready to publish" : "Not ready to publish";
      setIssues({ list, of: workflow.draft, title });
      setMessage(`${title}. ${plural(list.length, "issue")}.`);
    });
  const publish = () =>
    run("published", async (workflow) => {
      const published = await publishDraft(workflow.id, workflow.revision);
      const draft = { ...workflow.draft, version: published.version + 1 };
      setSaved({
        ...workflow,
        revision: published.revision,
        latest_version: published.version,
        draft,
      });
      setIssues(
        published.warnings.length
          ? { list: published.warnings, of: draft, title: "Published with warnings" }
          : null,
      );
      setMessage(`Version ${published.version} is published.`);
    });

  // The browser asks before the page is left, and so do links within the application.
  useEffect(() => {
    if (!dirty && !blocked) return;
    const beforeUnload = (event: BeforeUnloadEvent) => event.preventDefault();
    const click = (event: MouseEvent) => {
      const link = (event.target as Element).closest?.("a[href]");
      if (!link || link.getAttribute("href")?.startsWith("#")) return;
      if (window.confirm("Leave without saving? Your changes will be lost.")) return;
      event.preventDefault();
      event.stopPropagation();
    };
    window.addEventListener("beforeunload", beforeUnload);
    document.addEventListener("click", click, true);
    return () => {
      window.removeEventListener("beforeunload", beforeUnload);
      document.removeEventListener("click", click, true);
    };
  }, [dirty, blocked]);

  useEffect(() => {
    const keys = (event: KeyboardEvent) => {
      const target = event.target as Element;
      // Fields have their own undo, and a dialog is not the graph.
      if (target.closest("input, textarea, select, dialog") || readOnly) return;
      if (!(event.ctrlKey || event.metaKey) || event.key.toLowerCase() !== "z") return;
      event.preventDefault();
      setHistory(event.shiftKey ? model.redo : model.undo);
    };
    window.addEventListener("keydown", keys);
    return () => window.removeEventListener("keydown", keys);
  }, [readOnly]);

  const current = issues?.of === doc && !viewed ? issues.list : [];
  const marks: Marks = new Map();
  for (const issue of current) {
    for (const node of issue.nodes) {
      const mark = marks.get(node) ?? { errors: 0, warnings: 0 };
      mark[issue.severity === "error" ? "errors" : "warnings"] += 1;
      marks.set(node, mark);
    }
  }
  const edgeMarks = new Set(current.flatMap((issue) => issue.edges));
  const locate = (issue: Issue) => {
    const nodes = issue.nodes.filter((node) => doc.nodes.some((n) => n.id === node));
    select({ nodes: nodes.slice(0, 1), edges: nodes.length ? [] : issue.edges });
    if (nodes.length) void flow.fitView({ nodes: [{ id: nodes[0]! }], maxZoom: 1 });
    setSheet(nodes.length ? "panel" : null);
  };
  const cannot = busy !== null || blocked || unsafe || !doc.name || viewed !== null || archived;

  return (
    <div data-wide className="grid grid-cols-[minmax(0,1fr)] gap-3 text-sm">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0">
          <Link href="/workflows" className="text-accent underline">
            All workflows
          </Link>
          <h1 className="[overflow-wrap:anywhere]">{shown.name || "Unnamed workflow"}</h1>
          <p className="text-muted flex flex-wrap gap-x-3">
            <span>
              {archived
                ? "Archived"
                : saved.latest_version === null
                  ? "Draft only"
                  : `Published: version ${saved.latest_version}`}
            </span>
            <span className={dirty ? "text-wait font-medium" : ""}>
              {dirty ? "● Unsaved changes" : "All changes saved"}
            </span>
          </p>
        </div>
        <div role="toolbar" aria-label="Workflow" className="flex flex-wrap gap-2">
          {canEdit && (
            <>
              <Tool
                label="Undo"
                disabled={readOnly || !history.past.length}
                onClick={() => setHistory(model.undo)}
              >
                <Undo2 aria-hidden className="size-4" />
              </Tool>
              <Tool
                label="Redo"
                disabled={readOnly || !history.future.length}
                onClick={() => setHistory(model.redo)}
              >
                <Redo2 aria-hidden className="size-4" />
              </Tool>
            </>
          )}
          <button type="button" className={BUTTON} onClick={() => setDialog("history")}>
            <HistoryIcon aria-hidden className="size-4" />
            Versions
          </button>
          <Link href={`/schedules?workflow_id=${saved.id}`} className={BUTTON}>
            <CalendarClock aria-hidden className="size-4" />
            Schedules
          </Link>
          <Link href={`/webhooks?workflow_id=${saved.id}`} className={BUTTON}>
            <WebhookIcon aria-hidden className="size-4" />
            Webhooks
          </Link>
          <button type="button" className={BUTTON} disabled={cannot} onClick={() => void check()}>
            <CircleCheck aria-hidden className="size-4" />
            Check
          </button>
          {canEdit && (
            <>
              <button
                type="button"
                className={BUTTON}
                disabled={cannot || !dirty}
                onClick={() => {
                  setBusy("saved");
                  void save().then(() => setBusy(null));
                }}
              >
                <Save aria-hidden className="size-4" />
                {busy === "saved" ? "Saving" : "Save"}
              </button>
              <button
                type="button"
                className={PRIMARY}
                disabled={cannot}
                onClick={() => void publish()}
              >
                <Upload aria-hidden className="size-4" />
                Publish
              </button>
            </>
          )}
          <RunButton
            workflowId={saved.id}
            label="Run"
            icon={<Play aria-hidden className="size-4" />}
            version={saved.latest_version ?? 0}
            disabled={saved.latest_version === null || archived}
            note={
              dirty ? "Unsaved changes aren't part of any version, so they won't run." : undefined
            }
          />
        </div>
      </header>

      <p role="status" className="text-muted min-h-5">
        {message}
      </p>
      {archived && <Notice>This workflow is archived. It can be read, but not changed.</Notice>}
      {!canEdit && (
        <Notice>
          You can read and check this workflow{canRun && ", and run it"}. Changing it needs the role
          editor{!canRun && ", running it the role operator"}.
        </Notice>
      )}
      {unsafe && (
        <Notice>
          This workflow has whole numbers that are too large for a browser. Saving here would change
          them, so saving is off. Use the API.
        </Notice>
      )}
      {blocked && <Notice>Fix the field marked in the panel before saving.</Notice>}
      {problem && (
        <div role="alert" className="bg-surface border-bad rounded-lg border p-3">
          <p>{problem.text}</p>
          <ul>
            {problem.issues?.map((issue, index) => (
              <li key={index}>
                {issue.path}: {issue.message}
              </li>
            ))}
          </ul>
        </div>
      )}
      {viewed && (
        <div className="bg-accent-soft flex flex-wrap items-center gap-3 rounded-lg p-3">
          <p className="font-semibold">Version {viewed.version}, read only</p>
          {canEdit && (
            <button
              type="button"
              className={BUTTON}
              disabled={archived}
              onClick={() => setDialog("copy")}
            >
              Copy this version into the draft
            </button>
          )}
          <button
            type="button"
            className={BUTTON}
            onClick={() => {
              setViewed(null);
              select(NOTHING);
            }}
          >
            Back to the draft
          </button>
        </div>
      )}

      <div className="flex gap-2 lg:hidden">
        {canEdit && (
          <button
            type="button"
            className={BUTTON}
            disabled={readOnly}
            aria-expanded={sheet === "library"}
            onClick={() => setSheet(sheet === "library" ? null : "library")}
          >
            <Plus aria-hidden className="size-4" />
            Add node
          </button>
        )}
        <button
          type="button"
          className={BUTTON}
          aria-expanded={sheet === "panel"}
          onClick={() => setSheet(sheet === "panel" ? null : "panel")}
        >
          <PanelRight aria-hidden className="size-4" />
          Details
        </button>
      </div>

      <div
        className={`grid grid-cols-[minmax(0,1fr)] items-start gap-3 ${readOnly ? "lg:grid-cols-[minmax(0,1fr)_19rem]" : "lg:grid-cols-[13rem_minmax(0,1fr)_19rem]"}`}
      >
        {!readOnly && (
          <Sheet name="Node library" open={sheet === "library"} close={() => setSheet(null)}>
            <Library types={types} onAdd={add} />
          </Sheet>
        )}
        <div ref={area} className="min-w-0">
          <Canvas
            key={viewed ? `version ${viewed.version}` : "draft"}
            label={viewed ? `Version ${viewed.version}` : "Workflow graph"}
            className="h-[min(38rem,70dvh)]"
            doc={shown}
            types={types}
            selection={selection}
            onSelect={select}
            marks={marks}
            edgeMarks={edgeMarks}
            edit={
              readOnly
                ? undefined
                : {
                    move: (positions) => change(model.move(doc, positions)),
                    connect,
                    problem: (wanted) => model.connectionProblem(doc, types, wanted),
                    refused: setMessage,
                    remove,
                    drop: (name, at) => {
                      const type = types.find((t) => t.name === name && t.is_latest);
                      if (type) add(type, at);
                    },
                  }
            }
          />
          {shown.nodes.length === 0 && (
            <p className="text-muted mt-2">
              This workflow is empty. Add a node from the library. A Manual start begins it.
            </p>
          )}
        </div>
        <Sheet name="Details" open={sheet === "panel"} close={() => setSheet(null)}>
          <Panel
            doc={shown}
            types={types}
            selection={selection}
            readOnly={readOnly}
            change={change}
            connect={connect}
            remove={remove}
            onUnreadable={onUnreadable}
          />
        </Sheet>
      </div>

      {issues && !viewed && (
        <section aria-label="Issues" className="bg-surface border-line rounded-lg border p-3">
          <h2>{issues.title}</h2>
          {issues.of !== doc && (
            <p className="text-muted">Found before your latest changes. Check again.</p>
          )}
          <ul className="mt-2 grid gap-2">
            {issues.list.map((issue, index) => (
              <li key={index}>
                <button type="button" onClick={() => locate(issue)} className="text-left">
                  <span
                    className={`font-semibold ${issue.severity === "error" ? "text-bad" : "text-wait"}`}
                  >
                    {issue.severity === "error" ? "Error" : "Warning"}:
                  </span>{" "}
                  <span className="underline">{issue.message}</span>
                  {issue.hint && <span className="text-muted"> {issue.hint}</span>}
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}

      {dialog === "history" && (
        <Versions
          workflowId={saved.id}
          close={() => setDialog(null)}
          open={(version) => {
            setViewed({ ...version, doc: model.layout(version.doc) });
            select(NOTHING);
            setDialog(null);
          }}
        />
      )}
      {dialog === "copy" && viewed && (
        <Dialog title={`Copy version ${viewed.version}?`} onClose={() => setDialog(null)}>
          <p>
            It replaces the content of the draft here. Nothing is saved until you press Save, and
            Undo brings the draft back.
          </p>
          <div className="flex gap-3">
            <button
              type="button"
              className={PRIMARY}
              onClick={() => {
                setHistory((now) => model.commit(now, model.copyVersion(doc, viewed.doc)));
                setViewed(null);
                select(NOTHING);
                setDialog(null);
                setMessage(`Version ${viewed.version} is in the draft. Save to keep it.`);
              }}
            >
              Copy into the draft
            </button>
            <button type="button" className={BUTTON} onClick={() => setDialog(null)}>
              Cancel
            </button>
          </div>
        </Dialog>
      )}
      {conflict && (
        <Conflict
          mine={doc}
          other={conflict}
          keep={() => setConflict(null)}
          load={() => {
            const next = adopt(conflict);
            setSaved(next);
            setHistory(model.start(next.draft));
            select(NOTHING);
            setConflict(null);
            setMessage("The other version is loaded.");
          }}
          overwrite={async () => {
            // Exactly the revision that was shown: a third change opens the dialog again.
            const other = conflict;
            setConflict(null);
            setBusy("saved");
            try {
              const mine = model.changes(adopt(other).draft, doc);
              const next = adopt(await updateDraft(other.id, other.revision, mine));
              setSaved(next);
              setHistory((now) => (now.present === doc ? { ...now, present: next.draft } : now));
              setMessage("Saved over the other version.");
            } catch (error) {
              const failed = asApiError(error);
              if (failed.status === 412) {
                await getWorkflow(other.id).then(setConflict, () =>
                  setProblem(describeProblem(failed, "it was saved")),
                );
              } else setProblem(describeProblem(failed, "it was saved"));
            }
            setBusy(null);
          }}
        />
      )}
    </div>
  );
}

function Tool({
  label,
  disabled,
  onClick,
  children,
}: {
  label: string;
  disabled: boolean;
  onClick: () => void;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      disabled={disabled}
      onClick={onClick}
      className={`${BUTTON} px-2`}
    >
      {children}
    </button>
  );
}

function Notice({ children }: { children: ReactNode }) {
  return <p className="border-wait bg-surface rounded-lg border p-3">{children}</p>;
}

/** A column on wide screens, and a sheet at the bottom on narrow ones. */
function Sheet({
  name,
  open,
  close,
  children,
}: {
  name: string;
  open: boolean;
  close: () => void;
  children: ReactNode;
}) {
  return (
    <aside
      aria-label={name}
      onKeyDown={(event) => event.key === "Escape" && close()}
      className={`bg-surface border-line min-w-0 overflow-y-auto p-3 lg:static lg:block lg:max-h-[min(38rem,70dvh)] lg:rounded-lg lg:border ${
        open
          ? "fixed inset-x-0 bottom-0 z-20 max-h-[65dvh] rounded-t-xl border-t shadow-2xl"
          : "hidden"
      }`}
    >
      <button
        type="button"
        onClick={close}
        aria-label={`Close ${name.toLowerCase()}`}
        className={`${BUTTON} absolute top-3 right-3 px-2 lg:hidden`}
      >
        <X aria-hidden className="size-4" />
      </button>
      {children}
    </aside>
  );
}
