import { describe, expect, it } from "vitest";
import * as model from "@/lib/definition";
import type { Definition, NodeType } from "@/lib/definition";
import { fieldProblem, fieldsOf } from "@/lib/schema";
import contracts from "./node-types.json";

/** The answer of GET /node-types of this release. */
const TYPES = contracts.items as unknown as NodeType[];
const node = (id: string, kind: string, more: object = {}) => ({
  id,
  type: `core.${kind}`,
  type_version: 1,
  name: id,
  ...more,
});
const edge = (source: string, target: string, more: object = {}) => ({
  id: `${source}-${target}`,
  source,
  target,
  ...more,
});
const doc = (nodes: Definition["nodes"], edges: Definition["edges"] = []): Definition => ({
  schema_version: 1,
  id: "w",
  version: 1,
  name: "Test",
  nodes,
  edges,
});
const wanted = (source: string, target: string, sourcePort = "main") => ({
  source,
  sourcePort,
  target,
  targetPort: "main",
});

describe("connection rules", () => {
  const nodes = [
    node("start", "manual_start"),
    node("check", "condition"),
    node("pass", "pass_through"),
    node("join", "merge"),
    node("pick", "map_fields"),
    node("new", "http_of_a_later_release"),
  ];
  const connected = doc(nodes, [
    edge("start", "check"),
    edge("check", "pass", { source_port: "true" }),
  ]);
  const problem = (source: string, target: string, port?: string, on = connected) =>
    model.connectionProblem(on, TYPES, wanted(source, target, port));

  it("allows what the contracts allow", () => {
    expect(problem("pass", "join")).toBeNull();
    expect(problem("check", "join", "false")).toBeNull();
    const twice = model.connect(connected, wanted("pass", "join"));
    expect(problem("check", "join", "false", twice)).toBeNull();
  });

  it.each([
    ["pass", "pass", undefined, /itself/],
    ["pass", "start", undefined, /starts the workflow/],
    ["join", "pick", undefined, /sends array, but pick expects object/],
    ["start", "pass", undefined, /only one connection/],
    ["check", "pass", "true", /exists already/],
    ["pass", "new", undefined, /doesn't know/],
    ["pass", "join", "other", /port doesn't exist/],
  ])("refuses %s to %s", (source, target, port, reason) => {
    expect(problem(source, target, port)).toMatch(reason);
  });

  it("refuses a loop", () => {
    const chain = doc(
      [node("a", "pass_through"), node("b", "pass_through"), node("c", "pass_through")],
      [edge("a", "b"), edge("b", "c")],
    );
    expect(problem("c", "a", undefined, chain)).toMatch(/loop/);
  });

  it("has the same rule for data types as the core", () => {
    expect(model.canFeed("any", "object")).toBe(true);
    expect(model.canFeed("object", "any")).toBe(true);
    expect(model.canFeed("array", "object")).toBe(false);
  });
});

describe("round trip", () => {
  const full: Definition = {
    ...doc(
      [
        node("a", "manual_start", {
          metadata: { imported: { from: "x" }, editor: { color: "red" } },
        }),
        node("b", "http_of_a_later_release", { retry: { max_retries: 3 }, settings: { url: "u" } }),
      ],
      [edge("a", "b")],
    ),
    schema_version: 2,
    limits: { deadline_seconds: 60 },
    metadata: { editor: { zoom: 0.8 } },
  };

  it("keeps what the builder doesn't know, and only adds positions", () => {
    const placed = model.layout(full);
    expect(placed.nodes[0]?.metadata).toEqual({
      imported: { from: "x" },
      editor: { color: "red", x: 0, y: 0 },
    });
    expect(placed.nodes[1]).toMatchObject({ retry: { max_retries: 3 }, settings: { url: "u" } });
    expect(placed).toMatchObject({ limits: full.limits, metadata: full.metadata });
  });

  it("sends only the fields that changed", () => {
    const placed = model.layout(full);
    expect(model.changes(placed, placed)).toEqual({});
    expect(Object.keys(model.changes(placed, { ...placed, name: "New" }))).toEqual(["name"]);
  });

  it("copies a version into a draft without going back to an older format", () => {
    const old = { ...doc([node("a", "manual_start")]), version: 1 };
    const copy = model.copyVersion({ ...full, version: 4 }, old);
    expect(copy).toMatchObject({ version: 4, schema_version: 2, limits: {}, metadata: {} });
  });

  it("notices numbers that the browser has rounded", () => {
    expect(model.hasUnsafeNumbers(JSON.parse('{"a":[9007199254740993]}'))).toBe(true);
    expect(model.hasUnsafeNumbers({ a: [1e3, 1.5] })).toBe(false);
  });
});

describe("editing", () => {
  it("lays out by the longest path, and not on what is placed already", () => {
    const placed = model.layout(
      doc(
        [
          node("end", "merge"),
          node("start", "manual_start"),
          node("middle", "pass_through"),
          node("fixed", "constant", { metadata: { editor: { x: 5, y: 100 } } }),
        ],
        [edge("start", "middle"), edge("middle", "end"), edge("start", "end")],
      ),
    );
    const [end, begin, middle, fixed] = placed.nodes.map(model.positionOf);
    expect([begin!.x, middle!.x, end!.x]).toEqual([0, model.COLUMN, 2 * model.COLUMN]);
    // Below the placed node where it is in the way, and at the top where nothing is.
    expect([begin!.y, middle!.y, end!.y]).toEqual([2 * model.ROW, 2 * model.ROW, 0]);
    expect(fixed).toEqual({ x: 5, y: 100 });
  });

  it("lays out a thousand nodes in a chain", () => {
    const nodes = Array.from({ length: 1000 }, (_, i) => node(`n${i}`, "pass_through"));
    const edges = nodes.slice(1).map((n, i) => edge(`n${i}`, n.id));
    expect(model.positionOf(model.layout(doc(nodes, edges)).nodes[999]!)?.x).toBe(
      999 * model.COLUMN,
    );
  });

  it("gives new nodes free IDs, and removes their connections with them", () => {
    const constant = TYPES.find((type) => type.name === "core.constant")!;
    const one = model.addNode(doc([node("constant_1", "constant")]), constant, { x: 0, y: 0 });
    expect(one.id).toBe("constant_2");
    const linked = doc(one.doc.nodes, [edge("constant_1", "constant_2")]);
    expect(model.remove(linked, new Set(["constant_1"]), new Set()).edges).toEqual([]);
  });

  it("undoes and redoes, groups typing, and forgets the oldest changes", () => {
    const named = (name: string) => ({ ...doc([]), name });
    let history = model.start(named("0"));
    history = model.commit(history, named("a"), "name");
    history = model.commit(history, named("ab"), "name");
    expect(model.undo(history).present.name).toBe("0");
    expect(model.redo(model.undo(history)).present.name).toBe("ab");
    expect(model.commit(model.undo(history), named("c")).future).toEqual([]);
    for (let i = 0; i < 150; i += 1) history = model.commit(history, named(String(i)));
    expect(history.past).toHaveLength(model.HISTORY_LIMIT);
    expect(model.undo(model.start(named("x"))).present.name).toBe("x");
  });
});

describe("settings from a schema", () => {
  const settings = (name: string) =>
    fieldsOf(TYPES.find((type) => type.name === name)!.settings_schema);

  it("chooses a control for each property of the built-in types", () => {
    expect(settings("core.condition").map((f) => [f.name, f.kind, f.required])).toEqual([
      ["field", "string", true],
      ["operator", "enum", true],
      ["value", "json", false],
    ]);
    expect(settings("core.map_fields").map((f) => f.kind)).toEqual(["map"]);
    expect(settings("core.merge")).toEqual([]);
  });

  it("knows credentials, numbers, choices of null, and falls back to JSON", () => {
    const fields = fieldsOf({
      properties: {
        credential: { anyOf: [{ type: "string", pattern: "^[0-9a-f-]{36}$" }, { type: "null" }] },
        count: { type: "integer", minimum: 1 },
        flag: { type: "boolean" },
        nested: { type: "object", properties: { a: { type: "string" } } },
        list: { type: "array" },
        numbers: { type: "object", additionalProperties: { type: "number" } },
      },
    });
    expect(fields.map((f) => f.kind)).toEqual([
      "credential",
      "number",
      "boolean",
      "json",
      "json",
      "json",
    ]);
    expect(fieldProblem(fields[1]!, 0)).toBe("At least 1.");
    expect(fieldProblem(fields[1]!, 1.5)).toBe("A whole number.");
    expect(fieldProblem({ ...fields[1]!, required: true }, undefined)).toBe("This is required.");
  });
});
