/**
 * The support envelope the README publishes for the Agent Factory Portal
 * stays inside its evidence.
 *
 * README section 15 has a subsection, "Agent Factory Portal envelope
 * (opt-in)". Every line of its "Validated live" list ends with the evidence
 * record and the passage of that record the line rests on:
 *
 *   Record: [open items](docs/evidence/agent-factory-portal-open-items.md), "a passage of the record".
 *
 * This suite reads that subsection and the records it names. It fails when
 *
 *   - a line names no record and passage;
 *   - a named record is not a file under docs/evidence/;
 *   - a passage is not in the record it is cited from, word for word (the
 *     records are wrapped, so any run of whitespace compares as one space);
 *   - a passage is only in the part of a record that lists what the record
 *     does NOT prove;
 *   - a figure the line prints is in no record the line cites.
 *
 * It also holds the bounds the subsection has to state: narrower than the
 * main envelope, one nonproduction environment, deployed by operators through
 * scoped execution roles and by no pipeline, Amazon Cognito sign-in, and no
 * rollback on record.
 *
 * Whoever changes an evidence record, or a line of the list, runs this file.
 * It reads files only: no synthesis and no AWS call.
 *
 * Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
 * SPDX-License-Identifier: MIT-0
 */
import * as fs from "fs";
import * as path from "path";

const BLUEPRINT = path.join(__dirname, "..", "..");
// AGENTICAI_README_FILE points the suite at a draft, so that a change to the
// envelope can be checked, and a wrong line seen to fail, before it is written.
const README = process.env.AGENTICAI_README_FILE ?? path.join(BLUEPRINT, "README.md");

const MAIN_ENVELOPE = "Live-validated reference envelope";
const SUBSECTION = "Agent Factory Portal envelope (opt-in)";
const OUTSIDE = "Outside the current envelope";
/** The paragraph that opens the list of what was validated live. */
const LIST_LEAD = "**Validated live.**";
/** The records the envelope cannot do without: the two that hold what the portal is today. */
const REQUIRED_RECORDS = [
  "docs/evidence/agent-factory-portal-inventory-and-containment.md",
  "docs/evidence/agent-factory-portal-open-items.md",
];
const EVIDENCE_FILE = /^docs\/evidence\/[A-Za-z0-9._-]+\.md$/;
/** Headings under which a record lists what it does not prove. */
const NOT_PROVEN_HEADING = /^(Not validated|Not covered|What this record does not cover)/i;

type Anchor = { file: string; passage: string };
type Line = { text: string; claim: string; anchors: Anchor[] };
type EvidenceRecord = { whole: string; proven: string };

const oneSpace = (text: string): string => text.replace(/\s+/g, " ").trim();

/** A README subsection: from its heading to the next heading of its level or above. */
function subsectionOf(readme: string, title: string): string {
  const start = readme.indexOf(`\n### ${title}\n`);
  if (start < 0) return "";
  const body = readme.slice(start + 1);
  const next = body.slice(1).search(/\n#{1,3} /);
  return next < 0 ? body : body.slice(0, next + 1);
}

/** One line of the list: what it claims, and the records and passages it cites. */
function parseLine(text: string): Line {
  const at = text.lastIndexOf(" Record: ");
  const claim = at < 0 ? text : text.slice(0, at);
  const citation = at < 0 ? "" : text.slice(at);
  const anchors = [...citation.matchAll(/\[[^\]]+\]\(([^)\s]+)\), "([^"]+)"/g)].map((match) => ({
    file: match[1],
    passage: match[2],
  }));
  return { text, claim, anchors };
}

/** The bullets under the list's opening paragraph, up to the first line after them that is no bullet. */
function validatedLines(section: string): Line[] {
  const lines = section.split("\n");
  const lead = lines.findIndex((line) => line.startsWith(LIST_LEAD));
  if (lead < 0) return [];
  const found: Line[] = [];
  for (const line of lines.slice(lead + 1)) {
    if (line.startsWith("- ")) found.push(parseLine(line));
    else if (found.length > 0 || line.trim() !== "") break;
  }
  return found;
}

/** A record as text to search: all of it, and without the sections that list what it does not prove. */
function evidenceRecord(markdown: string): EvidenceRecord {
  const proven: string[] = [];
  let skipping = 0;
  let fenced = false;
  for (const line of markdown.split("\n")) {
    if (/^\s*(```|~~~)/.test(line)) fenced = !fenced;
    const heading = fenced ? null : /^(#{1,6}) +(.+?)\s*$/.exec(line);
    if (heading) {
      const level = heading[1].length;
      if (skipping > 0 && level <= skipping) skipping = 0;
      if (skipping === 0 && NOT_PROVEN_HEADING.test(heading[2])) skipping = level;
    }
    if (skipping === 0) proven.push(line);
  }
  return { whole: oneSpace(markdown), proven: oneSpace(proven.join("\n")) };
}

/** The figures a line prints, outside code spans and outside its citation. */
function figuresOf(claim: string): string[] {
  return claim.replace(/`[^`]*`/g, " ").match(/\d+(?:,\d{3})*(?:\.\d+)?/g) ?? [];
}

function holdsFigure(text: string, figure: string): boolean {
  const literal = figure.replace(/[.]/g, "\\.");
  return new RegExp(`(?<![\\d.,])${literal}(?![\\d]|[.,]\\d)`).test(text);
}

/** What is wrong with the lines against the records. Empty when every line rests on what it cites. */
function problems(lines: readonly Line[], recordOf: (file: string) => EvidenceRecord | undefined): string[] {
  const found: string[] = [];
  for (const line of lines) {
    const name = `"${line.text.slice(0, 48)}..."`;
    if (line.anchors.length === 0) {
      found.push(`${name} names no record and passage`);
      continue;
    }
    const cited: EvidenceRecord[] = [];
    for (const anchor of line.anchors) {
      const record = recordOf(anchor.file);
      if (record === undefined) {
        found.push(`${name} cites ${anchor.file}, which is not an evidence record`);
        continue;
      }
      cited.push(record);
      const passage = oneSpace(anchor.passage);
      if (!record.whole.includes(passage)) {
        found.push(`${name} cites a passage that is not in ${anchor.file}: ${anchor.passage}`);
      } else if (!record.proven.includes(passage)) {
        found.push(`${name} cites a passage that ${anchor.file} lists as not validated: ${anchor.passage}`);
      }
    }
    for (const figure of figuresOf(line.claim)) {
      if (!cited.some((record) => holdsFigure(record.proven, figure))) {
        found.push(`${name} prints the figure ${figure}, which is in no record it cites`);
      }
    }
  }
  return found;
}

const cache = new Map<string, EvidenceRecord | undefined>();
/** An evidence record of the repository, or undefined for anything that is not one. */
function repositoryRecord(file: string): EvidenceRecord | undefined {
  if (!cache.has(file)) {
    const absolute = path.join(BLUEPRINT, file);
    const isRecord = EVIDENCE_FILE.test(file) && fs.existsSync(absolute);
    cache.set(file, isRecord ? evidenceRecord(fs.readFileSync(absolute, "utf8")) : undefined);
  }
  return cache.get(file);
}

describe("the Agent Factory Portal envelope the README publishes", () => {
  const readme = fs.readFileSync(README, "utf8");
  const section = subsectionOf(readme, SUBSECTION);
  const lines = validatedLines(section);

  test("is a subsection of its own, between the main envelope and what is outside it", () => {
    const main = readme.indexOf(`\n### ${MAIN_ENVELOPE}\n`);
    const portal = readme.indexOf(`\n### ${SUBSECTION}\n`);
    const outside = readme.indexOf(`\n### ${OUTSIDE}\n`);
    expect(main).toBeGreaterThan(-1);
    expect(portal).toBeGreaterThan(main);
    expect(outside).toBeGreaterThan(portal);
    expect(readme.indexOf(`\n### ${SUBSECTION}\n`, portal + 1)).toBe(-1);
    // The main envelope keeps its own list: no line of it is about the portal.
    expect(subsectionOf(readme, MAIN_ENVELOPE)).not.toMatch(/portal/i);
  });

  test("states what bounds it", () => {
    const bounds: Array<[string, RegExp]> = [
      ["narrower than the main envelope", /narrower than the one above/],
      ["one nonproduction environment", /nonproduction environment/],
      ["no production deployment", /No production deployment is on record/],
      ["deployed by operators through scoped execution roles", /Operators deployed the stages[^\n]*execution roles/],
      ["deployed by no pipeline", /Neither the Platform pipeline nor the Workload pipeline deployed/],
      ["Amazon Cognito sign-in", /\*\*Amazon Cognito sign-in\.\*\*/],
      ["Microsoft Entra ID is not validated live", /Microsoft Entra ID sign-in[^\n.]*is not validated live/],
      ["no rollback on record", /They hold no rollback/],
    ];
    const missing = bounds.filter(([, pattern]) => !pattern.test(section)).map(([label]) => label);
    expect(missing).toEqual([]);
  });

  test("names evidence records that exist", () => {
    const named = [...new Set([...section.matchAll(/\]\((docs\/evidence\/[^)\s]+)\)/g)].map((match) => match[1]))];
    for (const file of REQUIRED_RECORDS) expect(named).toContain(file);
    for (const file of named) expect(repositoryRecord(file)).toBeDefined();
  });

  test("every line of the validated list rests on a passage of a record it names", () => {
    expect(lines.length).toBeGreaterThanOrEqual(8);
    expect(problems(lines, repositoryRecord)).toEqual([]);
  });

  test("keeps the rules of a public repository", () => {
    const emDash = String.fromCharCode(0x2014);
    expect(section.includes(emDash)).toBe(false);
    expect(section).not.toMatch(/(?<!\d)\d{12}(?!\d)/);
  });
});

describe("the check itself", () => {
  // A record of two parts, as the repository's records have them.
  const sample = evidenceRecord(
    [
      "# A record",
      "",
      "The edge module passed 10 of 10. The first refusal came after",
      "46.4 seconds, and 1,200 requests were sent.",
      "",
      "## Not validated yet",
      "",
      "- A Runtime with thousands of live sessions.",
      "",
      "## Residue",
      "",
      "Nothing was left behind.",
    ].join("\n"),
  );
  const recordOf = (file: string): EvidenceRecord | undefined =>
    file === "docs/evidence/sample.md" ? sample : undefined;
  const cite = (passage: string, file = "docs/evidence/sample.md"): string => ` Record: [sample](${file}), "${passage}".`;
  const check = (text: string): string[] => problems([parseLine(text)], recordOf);

  test("accepts a line that rests on its record, across a line break of the record", () => {
    expect(check(`- **Edge.** 10 of 10, first refused after 46.4 seconds.${cite("came after 46.4 seconds")}`)).toEqual([]);
    expect(check(`- **Residue.** None.${cite("Nothing was left behind.")}`)).toEqual([]);
  });

  test("reports a line that names no record and passage", () => {
    expect(check("- **Edge.** The edge module passed.")).toEqual([expect.stringContaining("names no record and passage")]);
  });

  test("reports a record that is not an evidence record", () => {
    const found = check(`- **Edge.** Passed.${cite("The edge module passed", "docs/AGENT_FACTORY_PORTAL.md")}`);
    expect(found).toEqual([expect.stringContaining("is not an evidence record")]);
    expect(repositoryRecord("docs/AGENT_FACTORY_PORTAL.md")).toBeUndefined();
    expect(repositoryRecord("docs/evidence/no-such-record.md")).toBeUndefined();
  });

  test("reports a passage the record does not hold", () => {
    const found = check(`- **Sign-in.** Validated.${cite("Microsoft Entra ID sign-in passed")}`);
    expect(found).toEqual([expect.stringContaining("is not in docs/evidence/sample.md")]);
  });

  test("reports a passage that the record lists as not validated", () => {
    const found = check(`- **Scale.** Validated.${cite("A Runtime with thousands of live sessions.")}`);
    expect(found).toEqual([expect.stringContaining("lists as not validated")]);
  });

  test("reports a figure that the cited record does not hold", () => {
    expect(check(`- **Edge.** 11 of 10.${cite("passed 10 of 10")}`)).toEqual([expect.stringContaining("the figure 11")]);
    // A figure is compared whole: 46 is not 46.4, and 200 is not 1,200.
    expect(check(`- **Edge.** After 46 seconds.${cite("passed 10 of 10")}`)).toEqual([expect.stringContaining("the figure 46")]);
    expect(check(`- **Edge.** 200 requests.${cite("passed 10 of 10")}`)).toEqual([expect.stringContaining("the figure 200")]);
    expect(check(`- **Edge.** 1,200 requests.${cite("passed 10 of 10")}`)).toEqual([]);
    // A figure inside a code span is a name, not a count.
    expect(check(`- **Edge.** In \`eu-west-1\`, 10 of 10.${cite("passed 10 of 10")}`)).toEqual([]);
  });
});
