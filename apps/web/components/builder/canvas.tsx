"use client";

import "@xyflow/react/dist/style.css";
import {
  Background,
  Controls,
  Handle,
  MiniMap,
  Position as Side,
  ReactFlow,
  type Edge as FlowEdge,
  type Node as FlowNode,
  type NodeChange,
  type NodeProps,
} from "@xyflow/react";
import { TriangleAlert } from "lucide-react";
import { useMemo, useState, type DragEvent, type ReactNode } from "react";
import { RunStateLabel } from "@/components/run-state";
import type { StepState } from "@/lib/api";
import {
  ends,
  positionOf,
  typeOf,
  type Connection,
  type Definition,
  type NodeType,
  type Position,
} from "@/lib/definition";

export type Selection = { nodes: string[]; edges: string[] };
export const NOTHING: Selection = { nodes: [], edges: [] };

type Ports = { name: string; type: string }[];
type Data = {
  name: string;
  typeTitle: string;
  known: boolean;
  inputs: Ports;
  outputs: Ports;
  state?: StepState;
  errors: number;
  warnings: number;
};
type StepNode = FlowNode<Data, "step">;

export type Marks = Map<string, { errors: number; warnings: number }>;

function Card({ data, selected }: NodeProps<StepNode>) {
  const failed = data.state === "failed" || data.errors > 0;
  return (
    <div
      className={`bg-surface w-56 rounded-lg border-2 text-left ${
        failed ? "border-bad" : selected ? "border-accent" : "border-line"
      } ${data.known ? "" : "border-dashed"} ${data.state === "skipped" ? "opacity-70" : ""} ${
        selected ? "shadow-lg" : ""
      }`}
    >
      <div className="px-3 py-2">
        <p className="truncate text-sm font-semibold" title={data.name}>
          {data.name}
        </p>
        <p className="text-muted truncate text-xs">{data.typeTitle}</p>
        {data.state && <RunStateLabel state={data.state} />}
        {(data.errors > 0 || data.warnings > 0) && (
          <p
            className={`mt-1 flex items-center gap-1 text-xs font-medium ${data.errors ? "text-bad" : "text-wait"}`}
          >
            <TriangleAlert aria-hidden className="size-3.5" />
            {data.errors > 0 ? `${data.errors} to fix` : `${data.warnings} to check`}
          </p>
        )}
      </div>
      <div className="border-line text-muted flex justify-between gap-2 border-t py-1 font-mono text-[10px] whitespace-nowrap">
        {(["inputs", "outputs"] as const).map((side) => (
          <ul key={side} className={side === "outputs" ? "ml-auto text-right" : ""}>
            {data[side].map((port) => (
              <li key={port.name} className="relative px-3 leading-5">
                <Handle
                  type={side === "inputs" ? "target" : "source"}
                  position={side === "inputs" ? Side.Left : Side.Right}
                  id={port.name}
                  aria-label={`${data.name}: ${port.name} ${side === "inputs" ? "input" : "output"} port`}
                />
                {port.name}
                {port.type && ` · ${port.type}`}
              </li>
            ))}
          </ul>
        ))}
      </div>
    </div>
  );
}

const NODE_TYPES = { step: Card };

type Props = {
  doc: Definition;
  types: NodeType[];
  label: string;
  selection: Selection;
  onSelect: (selection: Selection) => void;
  states?: Map<string, StepState>;
  marks?: Marks;
  edgeMarks?: Set<string>;
  /** Without these, nothing can be changed. */
  edit?: {
    move: (positions: Map<string, Position>) => void;
    connect: (connection: Connection) => void;
    problem: (connection: Connection) => string | null;
    refused: (reason: string) => void;
    remove: () => void;
    drop: (type: string, position: { clientX: number; clientY: number }) => void;
  };
  className?: string;
  children?: ReactNode;
};

const DRAG_TYPE = "application/flowforge-node";
export const startDrag = (event: DragEvent, type: string) => {
  event.dataTransfer.setData(DRAG_TYPE, type);
  event.dataTransfer.effectAllowed = "copy";
};

export function Canvas(props: Props) {
  const { doc, types, selection, onSelect, states, marks, edgeMarks, edit } = props;
  const [measured, setMeasured] = useState<Record<string, { width: number; height: number }>>({});
  const [dragged, setDragged] = useState<Map<string, Position>>(new Map());

  const nodes = useMemo(() => {
    const connected = new Map<string, { inputs: Set<string>; outputs: Set<string> }>();
    const portsOf = (id: string) => {
      let ports = connected.get(id);
      if (!ports) connected.set(id, (ports = { inputs: new Set(), outputs: new Set() }));
      return ports;
    };
    for (const edge of doc.edges) {
      const { source, sourcePort, target, targetPort } = ends(edge);
      portsOf(source).outputs.add(sourcePort);
      portsOf(target).inputs.add(targetPort);
    }
    const chosen = new Set(selection.nodes);
    return doc.nodes.map((node): StepNode => {
      const type = typeOf(types, node);
      // An unknown type gets the ports that are in use, so that its connections stay visible.
      const used = (side: "inputs" | "outputs") =>
        [...(connected.get(node.id)?.[side] ?? [])].map((name) => ({ name, type: "" }));
      const known = (ports: { name: string; data_type: string }[]) =>
        ports.map((port) => ({ name: port.name, type: port.data_type }));
      const state = states?.get(node.id);
      const mark = marks?.get(node.id);
      const typeTitle = type?.title ?? `Unknown node type: ${node.type} ${node.type_version}`;
      return {
        id: node.id,
        type: "step",
        position: dragged.get(node.id) ?? positionOf(node) ?? { x: 0, y: 0 },
        selected: chosen.has(node.id),
        measured: measured[node.id],
        ariaLabel: [node.name, typeTitle, state, mark?.errors ? `${mark.errors} errors` : ""]
          .filter(Boolean)
          .join(", "),
        data: {
          name: node.name,
          typeTitle,
          known: Boolean(type),
          inputs: type ? known(type.inputs) : used("inputs"),
          outputs: type ? known(type.outputs) : used("outputs"),
          state,
          errors: mark?.errors ?? 0,
          warnings: mark?.warnings ?? 0,
        },
      };
    });
  }, [doc, types, selection, states, marks, measured, dragged]);

  const edges = useMemo(() => {
    const chosen = new Set(selection.edges);
    return doc.edges.map((edge): FlowEdge => {
      const { source, sourcePort, target, targetPort } = ends(edge);
      const marked = edgeMarks?.has(edge.id);
      return {
        id: edge.id,
        source,
        sourceHandle: sourcePort,
        target,
        targetHandle: targetPort,
        selected: chosen.has(edge.id),
        label: marked ? "⚠ problem" : undefined,
        className: marked ? "marked" : undefined,
        ariaLabel: `Connection: ${source} (${sourcePort}) to ${target} (${targetPort})`,
      };
    });
  }, [doc, selection, edgeMarks]);

  const select = (kind: keyof Selection, changes: { id: string; selected: boolean }[]) => {
    if (!changes.length) return;
    const next = new Set(selection[kind]);
    for (const { id, selected } of changes) {
      if (selected) next.add(id);
      else next.delete(id);
    }
    onSelect({ ...selection, [kind]: [...next] });
  };

  const onNodesChange = (changes: NodeChange<StepNode>[]) => {
    const sizes: typeof measured = {};
    const places = new Map(dragged);
    const dropped = new Map<string, Position>();
    for (const change of changes) {
      if (change.type === "dimensions" && change.dimensions) sizes[change.id] = change.dimensions;
      if (change.type === "position") {
        const position = change.position ?? places.get(change.id);
        if (!position) continue;
        if (change.dragging) places.set(change.id, position);
        else {
          places.delete(change.id);
          dropped.set(change.id, position);
        }
      }
    }
    if (Object.keys(sizes).length) setMeasured((before) => ({ ...before, ...sizes }));
    if (changes.some((change) => change.type === "position")) setDragged(places);
    if (dropped.size) edit?.move(dropped);
    select(
      "nodes",
      changes.flatMap((change) => (change.type === "select" ? [change] : [])),
    );
  };

  return (
    <div
      className={`border-line bg-canvas overflow-hidden rounded-lg border ${props.className ?? ""}`}
      onDragOver={edit && ((event) => event.preventDefault())}
      onDrop={
        edit &&
        ((event) => {
          event.preventDefault();
          const type = event.dataTransfer.getData(DRAG_TYPE);
          if (type) edit.drop(type, event);
        })
      }
      onKeyDown={(event) => {
        // Only on the graph itself, so that Backspace on some button deletes nothing.
        const element = event.target as HTMLElement;
        const onGraph = element.matches(".react-flow__node, .react-flow__edge, .react-flow__pane");
        if (onGraph && (event.key === "Delete" || event.key === "Backspace")) edit?.remove();
      }}
    >
      <ReactFlow
        aria-label={props.label}
        nodes={nodes}
        edges={edges}
        nodeTypes={NODE_TYPES}
        onNodesChange={onNodesChange}
        onEdgesChange={(changes) =>
          select(
            "edges",
            changes.flatMap((change) => (change.type === "select" ? [change] : [])),
          )
        }
        nodesDraggable={Boolean(edit)}
        nodesConnectable={Boolean(edit)}
        deleteKeyCode={null}
        selectNodesOnDrag={false}
        isValidConnection={(c) =>
          !edit?.problem({
            source: c.source,
            sourcePort: c.sourceHandle ?? "",
            target: c.target,
            targetPort: c.targetHandle ?? "",
          })
        }
        onConnect={(c) =>
          edit?.connect({
            source: c.source,
            sourcePort: c.sourceHandle ?? "",
            target: c.target,
            targetPort: c.targetHandle ?? "",
          })
        }
        onConnectEnd={(_, { isValid, fromHandle, toHandle }) => {
          if (isValid || !fromHandle?.id || !toHandle?.id) return;
          const [from, to] =
            fromHandle.type === "source" ? [fromHandle, toHandle] : [toHandle, fromHandle];
          const reason = edit?.problem({
            source: from.nodeId,
            sourcePort: from.id ?? "",
            target: to.nodeId,
            targetPort: to.id ?? "",
          });
          if (reason) edit?.refused(reason);
        }}
        snapToGrid
        snapGrid={[20, 20]}
        fitView
        // Never so small that the names can't be read. The rest is reached by moving the graph.
        fitViewOptions={{ minZoom: 0.65, maxZoom: 1, padding: 0.1 }}
        minZoom={0.05}
        // Large workflows stay usable, because only what can be seen is drawn.
        onlyRenderVisibleElements={doc.nodes.length > 100}
      >
        <Background gap={20} />
        <Controls showInteractive={false} />
        <MiniMap
          pannable
          zoomable
          ariaLabel="Overview of the workflow"
          className="max-sm:hidden!"
          style={{ width: 130, height: 90 }}
        />
        {props.children}
      </ReactFlow>
    </div>
  );
}
