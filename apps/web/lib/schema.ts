/** Which control a property of a JSON Schema gets, and whether a value fits it. */

export type Schema = {
  type?: string;
  format?: string;
  enum?: unknown[];
  $ref?: string;
  $defs?: Record<string, Schema>;
  anyOf?: Schema[];
  title?: string;
  description?: string;
  properties?: Record<string, Schema>;
  required?: string[];
  additionalProperties?: Schema | boolean;
  minLength?: number;
  maxLength?: number;
  minimum?: number;
  maximum?: number;
  minProperties?: number;
  maxProperties?: number;
  items?: Schema;
  maxItems?: number;
};
export type Kind =
  "enum" | "credential" | "string" | "number" | "numbers" | "boolean" | "map" | "values" | "json";
export type Field = { name: string; label: string; required: boolean; kind: Kind; schema: Schema };

/** Follows references, and takes the other side of "something or null". */
function resolve(schema: Schema, root: Schema): Schema {
  const name = schema.$ref?.replace("#/$defs/", "");
  if (name) return resolve({ ...root.$defs?.[name], title: schema.title }, root);
  const options = schema.anyOf?.filter((option) => option.type !== "null");
  const [only] = options ?? [];
  return options?.length === 1 && only ? resolve({ title: schema.title, ...only }, root) : schema;
}

// What the titles of the schema would say badly.
const LABELS: Record<string, string> = {
  url: "URL",
  query: "Query parameters",
  timeout_seconds: "Timeout in seconds",
  expected_status: "Expected status",
  body_path: "Body from one path of the input",
  body_fields: "Body fields from the input",
  values: "Fixed values",
  paths: "Values from the input",
};

function kindOf(name: string, schema: Schema): Kind {
  if (schema.enum?.every((option) => typeof option === "string")) return "enum";
  if (schema.type === "string") return name === "credential" ? "credential" : "string";
  if (schema.type === "number" || schema.type === "integer") return "number";
  if (schema.type === "boolean") return "boolean";
  if (schema.type === "array" && schema.items?.type === "integer") return "numbers";
  const values = schema.additionalProperties;
  if (schema.type === "object" && !schema.properties && typeof values === "object") {
    if (values.type === "string") return "map";
    return values.$ref === "#/$defs/JsonValue" ? "values" : "json";
  }
  return "json";
}

export function fieldsOf(root: Record<string, unknown>): Field[] {
  const schema = root as Schema;
  return Object.entries(schema.properties ?? {}).map(([name, property]) => {
    const resolved = resolve(property, schema);
    return {
      name,
      label: LABELS[name] ?? resolved.title ?? name.charAt(0).toUpperCase() + name.slice(1),
      required: schema.required?.includes(name) ?? false,
      kind: kindOf(name, resolved),
      schema: resolved,
    };
  });
}

/** What is wrong with a value, as far as the schema says. The API checks everything again. */
export function fieldProblem({ schema, required, kind }: Field, value: unknown): string | null {
  if (value === undefined) return required ? "This is required." : null;
  if (kind === "string" && typeof value === "string") {
    if (value.length < (schema.minLength ?? 0)) return "This is required.";
    if (value.length > (schema.maxLength ?? Infinity)) {
      return `At most ${schema.maxLength} characters.`;
    }
  }
  if (kind === "number" && typeof value === "number") {
    if (schema.type === "integer" && !Number.isInteger(value)) return "A whole number.";
    if (value < (schema.minimum ?? -Infinity)) return `At least ${schema.minimum}.`;
    if (value > (schema.maximum ?? Infinity)) return `At most ${schema.maximum}.`;
  }
  if ((kind === "map" || kind === "values") && typeof value === "object" && value !== null) {
    const size = Object.keys(value).length;
    if (size < (schema.minProperties ?? 0)) return "Add at least one entry.";
    if (size > (schema.maxProperties ?? Infinity))
      return `At most ${schema.maxProperties} entries.`;
    const entries = schema.additionalProperties;
    // Only where the schema wants text: an empty path means everything.
    if (typeof entries === "object" && entries.minLength) {
      if (Object.values(value).some((entry) => entry === "")) return "Every entry needs a value.";
    }
  }
  return null;
}
