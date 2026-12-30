/**
 * The workflow builder edits the definition itself, so whatever it doesn't know about (metadata,
 * retry policies, limits, unknown node types) stays as it is.
 */

export type Port = { name: string; data_type: string };
export type NodeType = {
  name: string;
  version: number;
  title: string;
  description: string;
  is_start: boolean;
  is_latest: boolean;
  inputs: (Port & { required: boolean; multiple: boolean })[];
  outputs: Port[];
  settings_schema: Record<string, unknown>;
};
export type Settings = Record<string, unknown>;
export type WorkflowNode = {
  id: string;
  type: string;
  type_version: number;
  name: string;
  settings?: Settings;
  metadata?: Record<string, unknown>;
  retry?: unknown;
};
export type Edge = {
  id: string;
  source: string;
  source_port?: string;
  target: string;
  target_port?: string;
};
export type Definition = {
  schema_version: number;
  id: string;
  version: number;
  name: string;
  description?: string;
  nodes: WorkflowNode[];
  edges: Edge[];
  metadata?: Record<string, unknown>;
  limits?: unknown;
};
export type Position = { x: number; y: number };
export type Connection = { source: string; sourcePort: string; target: string; targetPort: string };

export const MAIN = "main";
export const COLUMN = 280;
export const ROW = 140;

export const typeOf = (types: NodeType[], node: WorkflowNode) =>
  types.find((type) => type.name === node.type && type.version === node.type_version);

export const ends = (edge: Edge): Connection => ({
  source: edge.source,
  sourcePort: edge.source_port ?? MAIN,
  target: edge.target,
  targetPort: edge.target_port ?? MAIN,
});

/** The same rule as DataType.can_feed in the core. */
export const canFeed = (from: string, to: string) => from === to || from === "any" || to === "any";

/** Why a connection isn't allowed, or null if it is. */
export function connectionProblem(
  doc: Definition,
  types: NodeType[],
  wanted: Connection,
): string | null {
  const source = doc.nodes.find((node) => node.id === wanted.source);
  const target = doc.nodes.find((node) => node.id === wanted.target);
  if (!source || !target) return "That node doesn't exist.";
  if (source === target) return "A node can't be connected to itself.";
  const from = typeOf(types, source);
  const to = typeOf(types, target);
  if (!from || !to) return "This release doesn't know the type of one of these nodes.";
  const output = from.outputs.find((port) => port.name === wanted.sourcePort);
  if (to.is_start) return `${target.name} starts the workflow, so nothing can lead to it.`;
  const input = to.inputs.find((port) => port.name === wanted.targetPort);
  if (!output || !input) return "That port doesn't exist.";
  const existing = doc.edges.map(ends);
  const same = existing.some(
    (edge) =>
      edge.source === wanted.source &&
      edge.sourcePort === wanted.sourcePort &&
      edge.target === wanted.target &&
      edge.targetPort === wanted.targetPort,
  );
  if (same) return "This connection exists already.";
  const taken = existing.some(
    (edge) => edge.target === wanted.target && edge.targetPort === wanted.targetPort,
  );
  if (taken && !input.multiple) {
    return `Input ${input.name} of ${target.name} accepts only one connection. Use a merge node.`;
  }
  if (!canFeed(output.data_type, input.data_type)) {
    return `${source.name} sends ${output.data_type}, but ${target.name} expects ${input.data_type}.`;
  }
  if (reaches(doc, wanted.target, wanted.source)) return "That would make a loop.";
  return null;
}

function reaches(doc: Definition, from: string, to: string): boolean {
  const next = successors(doc);
  const seen = new Set<string>();
  const open = [from];
  for (let node = open.pop(); node !== undefined; node = open.pop()) {
    if (node === to) return true;
    if (seen.has(node)) continue;
    seen.add(node);
    open.push(...(next.get(node) ?? []));
  }
  return false;
}

function successors(doc: Definition): Map<string, string[]> {
  const next = new Map<string, string[]>();
  for (const { source, target } of doc.edges) {
    const list = next.get(source);
    if (list) list.push(target);
    else next.set(source, [target]);
  }
  return next;
}

export function connect(doc: Definition, wanted: Connection): Definition {
  const edge: Edge = {
    id: freeId(new Set(doc.edges.map((e) => e.id)), "e"),
    source: wanted.source,
    source_port: wanted.sourcePort,
    target: wanted.target,
    target_port: wanted.targetPort,
  };
  return { ...doc, edges: [...doc.edges, edge] };
}

const freeId = (taken: Set<string>, prefix: string) => {
  let number = 1;
  while (taken.has(`${prefix}${number}`)) number += 1;
  return `${prefix}${number}`;
};

export function addNode(
  doc: Definition,
  type: NodeType,
  position: Position,
): { doc: Definition; id: string } {
  const prefix = `${type.name.slice(type.name.lastIndexOf(".") + 1).slice(0, 50)}_`;
  const id = freeId(new Set(doc.nodes.map((node) => node.id)), prefix);
  const node: WorkflowNode = {
    id,
    type: type.name,
    type_version: type.version,
    name: type.title,
    // An empty path means everything, so it is a choice that is already made.
    settings: (type.settings_schema.required as string[] | undefined)?.includes("path")
      ? { path: "" }
      : {},
    metadata: { editor: position },
  };
  return { doc: { ...doc, nodes: [...doc.nodes, node] }, id };
}

export const updateNode = (
  doc: Definition,
  id: string,
  change: (node: WorkflowNode) => WorkflowNode,
): Definition => ({
  ...doc,
  nodes: doc.nodes.map((node) => (node.id === id ? change(node) : node)),
});

/** Removes nodes with all of their connections, and connections. */
export function remove(doc: Definition, nodes: Set<string>, edges: Set<string>): Definition {
  return {
    ...doc,
    nodes: doc.nodes.filter((node) => !nodes.has(node.id)),
    edges: doc.edges.filter(
      (edge) => !edges.has(edge.id) && !nodes.has(edge.source) && !nodes.has(edge.target),
    ),
  };
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

export function positionOf(node: WorkflowNode): Position | null {
  const editor = node.metadata?.editor;
  if (!isRecord(editor) || typeof editor.x !== "number" || typeof editor.y !== "number") {
    return null;
  }
  return { x: editor.x, y: editor.y };
}

const moved = (node: WorkflowNode, position: Position): WorkflowNode => {
  const editor = node.metadata?.editor;
  return {
    ...node,
    metadata: {
      ...node.metadata,
      editor: { ...(isRecord(editor) ? editor : {}), x: position.x, y: position.y },
    },
  };
};

export const move = (doc: Definition, positions: Map<string, Position>): Definition => ({
  ...doc,
  nodes: doc.nodes.map((node) => {
    const to = positions.get(node.id);
    return to ? moved(node, to) : node;
  }),
});

/** The grid cells that a node at a position covers, at least in part. */
function cells({ x, y }: Position): string[] {
  const around = (value: number) => [...new Set([Math.floor(value), Math.ceil(value)])];
  return around(x / COLUMN).flatMap((column) => around(y / ROW).map((row) => `${column} ${row}`));
}

/**
 * Gives every node without a position one: a column for each step of the longest path to it, and
 * the first row in which it covers no node that is placed already. O(V + E).
 */
export function layout(doc: Definition): Definition {
  const missing = doc.nodes.filter((node) => !positionOf(node));
  if (!missing.length) return doc;
  const next = successors(doc);
  const waiting = new Map(doc.nodes.map((node) => [node.id, 0]));
  for (const { source, target } of doc.edges) {
    if (waiting.has(source) && waiting.has(target)) {
      waiting.set(target, (waiting.get(target) ?? 0) + 1);
    }
  }
  const depth = new Map<string, number>();
  const open = doc.nodes.filter((node) => !waiting.get(node.id)).map((node) => node.id);
  for (let index = 0; index < open.length; index += 1) {
    const id = open[index] as string;
    for (const target of next.get(id) ?? []) {
      depth.set(target, Math.max(depth.get(target) ?? 0, (depth.get(id) ?? 0) + 1));
      const left = (waiting.get(target) ?? 0) - 1;
      waiting.set(target, left);
      if (left === 0) open.push(target);
    }
  }
  const taken = new Set(
    doc.nodes.flatMap((node) => {
      const placed = positionOf(node);
      return placed ? cells(placed) : [];
    }),
  );
  const rows = new Map<number, number>();
  const positions = new Map<string, Position>();
  for (const node of missing) {
    const column = depth.get(node.id) ?? 0;
    let row = rows.get(column) ?? 0;
    while (taken.has(`${column} ${row}`)) row += 1;
    rows.set(column, row + 1);
    positions.set(node.id, { x: column * COLUMN, y: row * ROW });
  }
  return move(doc, positions);
}

/** JSON with sorted keys, to tell whether two values are the same. */
export function stable(value: unknown): string {
  return JSON.stringify(value, (_, item: unknown) =>
    isRecord(item)
      ? Object.fromEntries(Object.entries(item).sort(([a], [b]) => (a < b ? -1 : 1)))
      : item,
  );
}

/** The fields of the draft that differ. The server keeps whatever isn't sent. */
export function changes(before: Definition, after: Definition): Partial<Definition> {
  const keys = Object.keys(after) as (keyof Definition)[];
  return Object.fromEntries(
    keys
      .filter((key) => key !== "id" && key !== "version")
      .filter((key) => stable(before[key]) !== stable(after[key]))
      .map((key) => [key, after[key]]),
  );
}

/** The content of a published version as the new content of a draft. */
export function copyVersion(draft: Definition, version: Definition): Definition {
  const format = Math.max(draft.schema_version, version.schema_version);
  return layout({
    ...version,
    id: draft.id,
    version: draft.version,
    description: version.description ?? "",
    metadata: version.metadata ?? {},
    schema_version: format,
    ...(format === 2 ? { limits: version.limits ?? {} } : {}),
  });
}

/** Numbers that JavaScript has rounded already, so that saving them would change them. */
export function hasUnsafeNumbers(value: unknown): boolean {
  if (typeof value === "number") return Number.isInteger(value) && !Number.isSafeInteger(value);
  if (typeof value !== "object" || value === null) return false;
  return Object.values(value).some(hasUnsafeNumbers);
}

export const HISTORY_LIMIT = 100;
export type History = {
  past: Definition[];
  present: Definition;
  future: Definition[];
  /** Changes with the same key, such as typing into one field, are undone together. */
  key?: string;
};

export const start = (present: Definition): History => ({ past: [], present, future: [] });

export function commit(history: History, next: Definition, key?: string): History {
  if (next === history.present) return history;
  if (key && key === history.key) return { ...history, present: next, future: [] };
  const past = [...history.past, history.present].slice(-HISTORY_LIMIT);
  return { past, present: next, future: [], key };
}

export function undo(history: History): History {
  const previous = history.past.at(-1);
  if (!previous) return history;
  return {
    past: history.past.slice(0, -1),
    present: previous,
    future: [history.present, ...history.future],
  };
}

export function redo(history: History): History {
  const [next, ...future] = history.future;
  if (!next) return history;
  return { past: [...history.past, history.present], present: next, future };
}
