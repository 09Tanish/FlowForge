"use client";

import { Cable, Trash2 } from "lucide-react";
import { useId, useState, type FormEvent } from "react";
import { SettingsForm } from "@/components/builder/settings-form";
import { BUTTON, INPUT } from "@/components/styles";
import type { Selection } from "@/components/builder/canvas";
import {
  connectionProblem,
  ends,
  typeOf,
  updateNode,
  type Connection,
  type Definition,
  type NodeType,
  type WorkflowNode,
} from "@/lib/definition";
import { plural } from "@/lib/format";

type Props = {
  doc: Definition;
  types: NodeType[];
  selection: Selection;
  readOnly: boolean;
  change: (next: Definition, key?: string) => void;
  connect: (connection: Connection) => void;
  remove: () => void;
  onUnreadable: (field: string, unreadable: boolean) => void;
};

/** About the selected node or connection, or about the workflow if nothing is selected. */
export function Panel(props: Props) {
  const { doc, selection, readOnly, remove } = props;
  const node =
    selection.nodes.length === 1 ? doc.nodes.find((n) => n.id === selection.nodes[0]) : undefined;
  const count = selection.nodes.length + selection.edges.length;
  if (node) return <NodePanel key={node.id} node={node} {...props} />;
  if (count) {
    const edge = count === 1 ? doc.edges.find((e) => e.id === selection.edges[0]) : undefined;
    return (
      <div className="grid gap-3">
        <h2>{edge ? "Connection" : "Selection"}</h2>
        {edge ? (
          <p className="[overflow-wrap:anywhere]">{describe(doc, ends(edge))}</p>
        ) : (
          <p>
            {plural(selection.nodes.length, "node")} and{" "}
            {plural(selection.edges.length, "connection")}. Arrow keys move the nodes.
          </p>
        )}
        {!readOnly && <RemoveButton onClick={remove}>Delete the selection</RemoveButton>}
      </div>
    );
  }
  return <WorkflowPanel {...props} />;
}

const nameOf = (doc: Definition, id: string) => doc.nodes.find((n) => n.id === id)?.name ?? id;
const describe = (doc: Definition, c: Connection) =>
  `${nameOf(doc, c.source)} (${c.sourcePort}) to ${nameOf(doc, c.target)} (${c.targetPort})`;

function RemoveButton({ onClick, children }: { onClick: () => void; children: string }) {
  return (
    <button type="button" onClick={onClick} className={`${BUTTON} text-bad justify-self-start`}>
      <Trash2 aria-hidden className="size-4" />
      {children}
    </button>
  );
}

function WorkflowPanel({ doc, readOnly, change }: Props) {
  const name = useId();
  const description = useId();
  return (
    <div className="grid gap-3">
      <h2>Workflow</h2>
      <div className="grid gap-1">
        <label htmlFor={name} className="font-medium">
          Name
        </label>
        <input
          id={name}
          disabled={readOnly}
          value={doc.name}
          maxLength={200}
          aria-invalid={!doc.name}
          onChange={(event) => change({ ...doc, name: event.target.value }, "name")}
          className={INPUT}
        />
        {!doc.name && <p className="text-bad text-xs font-medium">A name is required.</p>}
      </div>
      <div className="grid gap-1">
        <label htmlFor={description} className="font-medium">
          Description
        </label>
        <textarea
          id={description}
          disabled={readOnly}
          value={doc.description ?? ""}
          maxLength={5000}
          onChange={(event) => change({ ...doc, description: event.target.value }, "description")}
          className={`${INPUT} min-h-24`}
        />
      </div>
      {doc.limits !== undefined && doc.limits !== null && (
        <p className="text-muted">The limits of this workflow are kept unchanged.</p>
      )}
      <p className="text-muted">Select a node to set it up and to connect it.</p>
    </div>
  );
}

function NodePanel({ node, ...props }: Props & { node: WorkflowNode }) {
  const { doc, types, readOnly, change, remove, onUnreadable } = props;
  const type = typeOf(types, node);
  const name = useId();
  const connections = doc.edges.filter((e) => e.source === node.id || e.target === node.id);
  return (
    <div className="grid gap-4">
      <div>
        <h2>{type?.title ?? "Unknown node type"}</h2>
        <p className="text-muted mt-1">
          {type?.description ??
            "This release doesn't know this type. The node is kept as it is when you save."}
        </p>
        <p className="text-muted mt-1 font-mono text-xs [overflow-wrap:anywhere]">
          {node.id} · {node.type} {node.type_version}
        </p>
      </div>
      <div className="grid gap-1">
        <label htmlFor={name} className="font-medium">
          Node name
        </label>
        <input
          id={name}
          disabled={readOnly}
          value={node.name}
          maxLength={200}
          aria-invalid={!node.name}
          onChange={(event) =>
            change(
              updateNode(doc, node.id, (n) => ({ ...n, name: event.target.value })),
              `name ${node.id}`,
            )
          }
          className={INPUT}
        />
        {!node.name && <p className="text-bad text-xs font-medium">A name is required.</p>}
      </div>
      {type ? (
        <SettingsForm
          node={node}
          type={type}
          disabled={readOnly}
          onUnreadable={onUnreadable}
          onChange={(settings, field) =>
            change(
              updateNode(doc, node.id, (n) => ({ ...n, settings })),
              `${field} ${node.id}`,
            )
          }
        />
      ) : (
        <pre
          tabIndex={0}
          aria-label="Settings"
          className="border-line bg-canvas max-h-60 overflow-auto rounded-md border p-2 text-xs whitespace-pre-wrap"
        >
          {JSON.stringify(node.settings ?? {}, null, 2)}
        </pre>
      )}
      {node.retry !== undefined && node.retry !== null && (
        <p className="text-muted">This node has a retry policy. It is kept unchanged.</p>
      )}
      <div className="grid gap-2">
        <h3 className="font-semibold">Connections</h3>
        {connections.length === 0 && <p className="text-muted">None yet.</p>}
        <ul className="grid gap-1">
          {connections.map((edge) => (
            <li key={edge.id} className="flex items-start justify-between gap-2">
              <span className="min-w-0 [overflow-wrap:anywhere]">{describe(doc, ends(edge))}</span>
              {!readOnly && (
                <button
                  type="button"
                  aria-label={`Remove connection ${describe(doc, ends(edge))}`}
                  onClick={() =>
                    change({ ...doc, edges: doc.edges.filter((e) => e.id !== edge.id) })
                  }
                  className={`${BUTTON} px-2`}
                >
                  <Trash2 aria-hidden className="size-4" />
                </button>
              )}
            </li>
          ))}
        </ul>
      </div>
      {!readOnly && type && type.outputs.length > 0 && <ConnectTo node={node} {...props} />}
      {!readOnly && <RemoveButton onClick={remove}>Delete node</RemoveButton>}
    </div>
  );
}

/** The way to connect without a pointer. It offers only what is allowed. */
function ConnectTo({ node, doc, types, connect }: Props & { node: WorkflowNode }) {
  const outputs = typeOf(types, node)?.outputs ?? [];
  const [port, setPort] = useState(outputs[0]?.name ?? "");
  const [chosen, setChosen] = useState("");
  const output = useId();
  const target = useId();
  const options = doc.nodes.flatMap((other) =>
    (typeOf(types, other)?.inputs ?? []).flatMap((input) => {
      const wanted = {
        source: node.id,
        sourcePort: port,
        target: other.id,
        targetPort: input.name,
      };
      return connectionProblem(doc, types, wanted)
        ? []
        : [{ key: `${other.id} ${input.name}`, label: `${other.name} (${input.name})`, wanted }];
    }),
  );
  const selected = options.find((option) => option.key === chosen);
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (selected) connect(selected.wanted);
    setChosen("");
  };
  return (
    <form
      onSubmit={submit}
      aria-label="Connect to"
      className="border-line grid gap-2 border-t pt-3"
    >
      <h3 className="font-semibold">Connect to…</h3>
      {outputs.length > 1 && (
        <>
          <label htmlFor={output}>From output</label>
          <select
            id={output}
            value={port}
            onChange={(event) => setPort(event.target.value)}
            className={INPUT}
          >
            {outputs.map((o) => (
              <option key={o.name} value={o.name}>
                {o.name}
              </option>
            ))}
          </select>
        </>
      )}
      <label htmlFor={target}>To node</label>
      <select
        id={target}
        value={selected ? chosen : ""}
        onChange={(event) => setChosen(event.target.value)}
        className={INPUT}
      >
        <option value="">{options.length ? "Choose" : "Nothing can be connected"}</option>
        {options.map((option) => (
          <option key={option.key} value={option.key}>
            {option.label}
          </option>
        ))}
      </select>
      <button type="submit" disabled={!selected} className={`${BUTTON} justify-self-start`}>
        <Cable aria-hidden className="size-4" />
        Connect
      </button>
    </form>
  );
}
