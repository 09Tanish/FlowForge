"use client";

import { useId, useState } from "react";
import { startDrag } from "@/components/builder/canvas";
import { INPUT } from "@/components/styles";
import type { NodeType } from "@/lib/definition";

/** The latest version of each node type. Click, press Enter or drag one onto the graph. */
export function Library({ types, onAdd }: { types: NodeType[]; onAdd: (type: NodeType) => void }) {
  const [search, setSearch] = useState("");
  const id = useId();
  const wanted = search.trim().toLowerCase();
  const found = types.filter(
    (type) =>
      type.is_latest &&
      `${type.title} ${type.name} ${type.description}`.toLowerCase().includes(wanted),
  );
  return (
    <div className="grid gap-3">
      <h2>Nodes</h2>
      <div className="grid gap-1">
        <label htmlFor={id} className="sr-only">
          Search nodes
        </label>
        <input
          id={id}
          type="search"
          placeholder="Search"
          value={search}
          onChange={(event) => setSearch(event.target.value)}
          className={INPUT}
        />
      </div>
      {found.length === 0 && <p className="text-muted">No node type fits.</p>}
      <ul className="grid gap-2">
        {found.map((type) => (
          <li key={type.name}>
            <button
              type="button"
              draggable
              onDragStart={(event) => startDrag(event, type.name)}
              onClick={() => onAdd(type)}
              aria-label={`Add ${type.title}`}
              className="border-line bg-surface hover:border-accent w-full cursor-grab! rounded-md border p-2 text-left"
            >
              <span className="block font-semibold">{type.title}</span>
              <span className="text-muted block text-xs">{type.description}</span>
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}
