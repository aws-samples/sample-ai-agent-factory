/**
 * The dependency graph of a synthesized template, for conformance suites.
 *
 * AWS CloudFormation refuses a template whose resources depend on each other
 * in a circle, and it finds that out when the stack is deployed: synthesis
 * does not look. A suite uses `dependencyCycle` to find such a circle first.
 * Test code only.
 *
 * Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
 * SPDX-License-Identifier: MIT-0
 */

export interface TemplateJson {
  readonly Resources?: Record<string, unknown>;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** The names inside `${...}` of an Fn::Sub string. `${!Name}` is a literal and names nothing. */
function substituted(text: string): string[] {
  return [...text.matchAll(/\$\{([^!}][^}]*)\}/g)].map((match) => match[1].split(".")[0].trim());
}

/**
 * The logical ids one resource depends on: what it names with Ref,
 * Fn::GetAtt and Fn::Sub anywhere in its definition, and its DependsOn.
 * Names that are not resources of the template (parameters, pseudo
 * parameters, Fn::Sub variables) are left out.
 */
export function dependenciesOf(resource: unknown, ids: ReadonlySet<string>): Set<string> {
  const found = new Set<string>();
  const add = (name: unknown): void => {
    if (typeof name === "string" && ids.has(name)) found.add(name);
  };
  const walk = (value: unknown): void => {
    if (Array.isArray(value)) {
      value.forEach(walk);
      return;
    }
    if (!isRecord(value)) return;
    for (const [key, inner] of Object.entries(value)) {
      if (key === "Ref") {
        add(inner);
      } else if (key === "Fn::GetAtt") {
        add(Array.isArray(inner) ? inner[0] : typeof inner === "string" ? inner.split(".")[0] : undefined);
      } else if (key === "Fn::Sub") {
        const [text, variables] = Array.isArray(inner) ? inner : [inner, undefined];
        const own = isRecord(variables) ? new Set(Object.keys(variables)) : new Set<string>();
        if (typeof text === "string") substituted(text).filter((name) => !own.has(name)).forEach(add);
        walk(variables);
      } else if (key === "DependsOn") {
        (Array.isArray(inner) ? inner : [inner]).forEach(add);
      } else {
        walk(inner);
      }
    }
  };
  walk(resource);
  return found;
}

/**
 * A circle of dependencies in the template, as the logical ids along it with
 * the first one repeated at the end. Undefined when there is none.
 */
export function dependencyCycle(template: TemplateJson): string[] | undefined {
  const resources = template.Resources ?? {};
  const ids = new Set(Object.keys(resources));
  const edges = new Map<string, string[]>();
  for (const [id, resource] of Object.entries(resources)) {
    // A resource that names itself is a circle of one.
    edges.set(id, [...dependenciesOf(resource, ids)].sort());
  }
  const done = new Set<string>();
  const path: string[] = [];
  const onPath = new Set<string>();
  const visit = (id: string): string[] | undefined => {
    if (onPath.has(id)) return [...path.slice(path.indexOf(id)), id];
    if (done.has(id)) return undefined;
    path.push(id);
    onPath.add(id);
    for (const next of edges.get(id) ?? []) {
      const cycle = visit(next);
      if (cycle) return cycle;
    }
    path.pop();
    onPath.delete(id);
    done.add(id);
    return undefined;
  };
  for (const id of [...ids].sort()) {
    const cycle = visit(id);
    if (cycle) return cycle;
  }
  return undefined;
}
