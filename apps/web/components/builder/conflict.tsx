"use client";

import { useState } from "react";
import { Dialog } from "@/components/dialog";
import { BUTTON, PRIMARY } from "@/components/styles";
import { stable, type Definition } from "@/lib/definition";
import { formatDate, plural } from "@/lib/format";
import type { Workflow } from "@/lib/workflows";

type Props = {
  mine: Definition;
  other: Workflow;
  keep: () => void;
  load: () => void;
  overwrite: () => Promise<void>;
};

/** Somebody else saved first. Nothing is overwritten without asking twice. */
export function Conflict({ mine, other, keep, load, overwrite }: Props) {
  const [confirming, setConfirming] = useState(false);
  const theirs = other.draft;
  return (
    <Dialog title="Somebody else has saved this workflow" onClose={keep}>
      <p>
        The other version was saved on {formatDate(other.updated_at)}. Your changes aren&apos;t
        saved, and nothing is overwritten.
      </p>
      <table className="border-line w-full border-collapse text-left [&_td]:border-t [&_td]:py-1 [&_td]:pr-3 [&_td]:align-top [&_th]:py-1 [&_th]:pr-3">
        <thead>
          <tr>
            <th scope="col">
              <span className="sr-only">What</span>
            </th>
            <th scope="col">Yours</th>
            <th scope="col">The other one</th>
          </tr>
        </thead>
        <tbody>
          {(
            [
              ["Name", mine.name, theirs.name],
              ["Nodes", plural(mine.nodes.length, "node"), plural(theirs.nodes.length, "node")],
              [
                "Connections",
                plural(mine.edges.length, "connection"),
                plural(theirs.edges.length, "connection"),
              ],
              ["Only there", onlyIn(mine, theirs), onlyIn(theirs, mine)],
            ] as const
          ).map(([what, left, right]) => (
            <tr key={what}>
              <th scope="row" className="border-line border-t font-medium">
                {what === "Only there" ? "Nodes only in one" : what}
              </th>
              <td className="border-line [overflow-wrap:anywhere]">{left}</td>
              <td className="border-line [overflow-wrap:anywhere]">{right}</td>
            </tr>
          ))}
          <tr>
            <th scope="row" className="border-line border-t font-medium">
              Changed nodes
            </th>
            <td colSpan={2} className="border-line">
              {changed(mine, theirs)}
            </td>
          </tr>
        </tbody>
      </table>
      {confirming ? (
        <div role="alert" className="border-bad grid gap-3 border-l-2 pl-3">
          <p className="font-semibold">
            Replace the other version with yours? Its changes are lost.
          </p>
          <div className="flex flex-wrap gap-2">
            <button type="button" className={PRIMARY} onClick={() => void overwrite()}>
              Yes, replace the other version
            </button>
            <button type="button" className={BUTTON} onClick={() => setConfirming(false)}>
              No
            </button>
          </div>
        </div>
      ) : (
        <div className="flex flex-wrap gap-2">
          <button type="button" className={PRIMARY} onClick={keep}>
            Keep editing
          </button>
          <button type="button" className={BUTTON} onClick={load}>
            Load the other version
          </button>
          <button type="button" className={BUTTON} onClick={() => setConfirming(true)}>
            Save mine over it
          </button>
        </div>
      )}
      <p className="text-muted">Loading the other version discards your unsaved changes.</p>
    </Dialog>
  );
}

const names = (list: string[]) =>
  list.length
    ? `${list.slice(0, 5).join(", ")}${list.length > 5 ? ` and ${list.length - 5} more` : ""}`
    : "None";

function onlyIn(without: Definition, within: Definition): string {
  const known = new Set(without.nodes.map((node) => node.id));
  return names(within.nodes.filter((node) => !known.has(node.id)).map((node) => node.name));
}

function changed(mine: Definition, theirs: Definition): string {
  const other = new Map(theirs.nodes.map((node) => [node.id, stable(node)]));
  return names(
    mine.nodes
      .filter((node) => other.has(node.id) && other.get(node.id) !== stable(node))
      .map((node) => node.name),
  );
}
