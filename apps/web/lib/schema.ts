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
};
export type Kind = "enum" | "credential" | "string" | "number" | "boolean" | "map" | "json";
export type Field = { name: string; label: string; required: boolean; kind: Kind; schema: Schema };

/** Follows references, and takes the other side of "something or null". */
function resolve(schema: Schema, root: Schema): Schema {
  const name = schema.$ref?.replace("#/$defs/", "");
  if (name) return resolve({ ...root.$defs?.[name], title: schema.title }, root);
  const options = schema.anyOf?.filter((option) => option.type !== "null");
  const [only] = options ?? [];
  return options?.length === 1 && only ? resolve({ title: schema.title, ...only }, root) : schema;
}

function kindOf(schema: Schema): Kind {
  if (schema.enum?.every((option) => typeof option === "string")) return "enum";
  if (schema.type === "string") {
    return schema.format === "credential-id" ? "credential" : "string";
  }
  if (schema.type === "number" || schema.type === "integer") return "number";
  if (schema.type === "boolean") return "boolean";
  const values = schema.additionalProperties;
  if (schema.type === "object" && !schema.properties && typeof values === "object") {
    return values.type === "string" ? "map" : "json";
  }
  return "json";
}

export function fieldsOf(root: Record<string, unknown>): Field[] {
  const schema = root as Schema;
  return Object.entries(schema.properties ?? {}).map(([name, property]) => {
    const resolved = resolve(property, schema);
    return {
      name,
      label: resolved.title ?? name.charAt(0).toUpperCase() + name.slice(1),
      required: schema.required?.includes(name) ?? false,
      kind: kindOf(resolved),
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
  if (kind === "map" && typeof value === "object" && value !== null) {
    const size = Object.keys(value).length;
    if (size < (schema.minProperties ?? 0)) return "Add at least one entry.";
    if (size > (schema.maxProperties ?? Infinity))
      return `At most ${schema.maxProperties} entries.`;
    if (Object.values(value).some((entry) => entry === "")) return "Every entry needs a value.";
  }
  return null;
}
