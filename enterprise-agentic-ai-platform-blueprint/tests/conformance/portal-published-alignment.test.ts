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
 * A line may name more than one, separated by "; ", and ends with the full
 * stop after the last passage.
 *
 * What a line of the list is: every list item from the paragraph that opens
 * the list to the end of the subsection, whatever its marker ("-", "*", "+"
 * or a number), however it is indented, and whether or not a blank line
 * stands before it. An item under another item is a line of its own, and the
 * lines that continue an item are part of it. Each line carries its own
 * record and passage: none borrows the one of the line above.
 *
 * This suite reads that subsection and the records it names. It fails when
 *
 *   - a line names no record and passage;
 *   - a line says anything after its record and passage, or names records in
 *     more than one place;
 *   - text that is no line of the list stands between two lines of it;
 *   - a named record is not a file under docs/evidence/, or is called by
 *     words its own title does not hold;
 *   - a passage is shorter than four words, or is not in the record it is
 *     cited from, word for word (the records are wrapped, so any run of
 *     whitespace compares as one space);
 *   - a passage is only in a part of a record that says what the record does
 *     NOT prove: a section under such a heading; a table row, a list item or
 *     a sentence of a paragraph that says "not validated", "not run", "not
 *     started" and the like; or the list a paragraph opens with such a
 *     sentence;
 *   - two lines rest on the same passage of the same record;
 *   - a figure the line prints is in no record the line cites;
 *   - a line does not name the commit whose build its run was made on (the
 *     abbreviated id of the commit, in a code span), or names a commit that
 *     no record it cites names. A validation is of one build: a line that
 *     names none reads as a statement about whatever the reader has checked
 *     out. Where the record a line rests on names no commit, the line says
 *     so in words ("names no commit"), and then no record it cites may name
 *     one.
 *
 * What it cannot tell: whether a passage that is in a record supports the
 * line that cites it, whether the run a line describes was made on the build
 * the line names, and what the subsection says outside the list (the
 * paragraphs before the list and after its last line). That is a reviewer's
 * judgement.
 *
 * It also holds the bounds the subsection has to state: the build that was
 * validated, narrower than the main envelope, one nonproduction environment,
 * deployed by operators through scoped execution roles and by no pipeline,
 * Amazon Cognito sign-in, and no rollback on record.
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
/**
 * The words with which a record says that a check did not happen or a result
 * was not obtained. "does not run" and its like say what something does, not
 * that a run is missing, so an auxiliary before "not run" does not count.
 */
const NOT_PROVEN =
  /\bnot (?:yet )?(?:validated|started|finished|proven|measured|covered|repeated|tested|exercised)\b|(?<!\b(?:does|do|did|will|would|can|could|should|must|may|might) )\bnot (?:yet )?run\b/i;
/** The start of a list item: a marker of any kind, at any indentation. */
const LIST_ITEM = /^\s*(?:[-*+]|\d+[.)])\s+/;
/** Where a sentence of a paragraph ends and the next begins. */
const SENTENCE_END = /(?<=[.!?])\s+(?=[A-Z"'`([*])/;
/** One record and passage: `[what the record is called](its file), "the passage"`. */
const ANCHOR = /\[([^\]]+)\]\(([^)\s]+)\), "([^"]+)"/;
/** What a line ends with: its records and passages, and the full stop. */
const CITATION = new RegExp(`^ Record: ${ANCHOR.source}(?:; ${ANCHOR.source})*\\.$`);
/** A passage is a phrase: fewer words than this anchor nothing. */
const PASSAGE_WORDS = 4;
/** A commit of this repository as a line and a record name it: its abbreviated id, in a code span. */
const COMMIT = /`([0-9a-f]{7,40})`/g;
/** How a line says that the record it rests on names no commit. */
const NAMES_NO_COMMIT = /\bnames no commit\b/;
/** The bound that names the build the branch publishes, and the commit it names. */
const PUBLISHED_BUILD = /\*\*The build that was validated\.\*\*[^\n]*?commit `([0-9a-f]{7,40})`/;

type Anchor = { label: string; file: string; passage: string };
type Line = {
  text: string;
  claim: string;
  anchors: Anchor[];
  /** What the line holds from " Record: " on, when that is not exactly its records and passages. */
  malformed?: string;
};
/** The lines of the list, and the text between two of them that is no line. */
type List = { lines: Line[]; strays: string[] };
type EvidenceRecord = { whole: string; proven: string; title: string };

const oneSpace = (text: string): string => text.replace(/\s+/g, " ").trim();
const wordsOf = (text: string): string[] => text.toLowerCase().match(/[a-z0-9]+(?:-[a-z0-9]+)*/g) ?? [];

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
  // Without the marker of the item: the number of a numbered item is no figure of the claim.
  const claim = (at < 0 ? text : text.slice(0, at)).replace(LIST_ITEM, "");
  const citation = at < 0 ? "" : text.slice(at);
  const anchors = [...citation.matchAll(new RegExp(ANCHOR.source, "g"))].map((match) => ({
    label: match[1],
    file: match[2],
    passage: match[3],
  }));
  return { text, claim, anchors, ...(at >= 0 && !CITATION.test(citation) ? { malformed: citation.trim() } : {}) };
}

/**
 * The list under its opening paragraph: every list item to the end of the
 * subsection, each with the lines that continue it, and whatever stands
 * between two items without being one.
 *
 * A line continues an item when it is indented or follows it without a blank
 * line. Any other text is a paragraph. One that stands after the first item
 * and before the last is reported: it reads as part of the list and carries
 * no record. What stands before the first item belongs to the opening
 * paragraph, and what stands after the last one closes the subsection.
 */
function validatedList(section: string): List {
  const all = section.split("\n");
  const lead = all.findIndex((line) => line.startsWith(LIST_LEAD));
  if (lead < 0) return { lines: [], strays: [] };
  const items: string[] = [];
  /** Paragraphs, each with the number of items before it. */
  const paragraphs: Array<{ after: number; text: string }> = [];
  let previousBlank = false;
  let inItem = false;
  for (const line of all.slice(lead + 1)) {
    const blank = line.trim() === "";
    if (blank) {
      // A blank line ends a paragraph. An item goes on only with an indented line.
    } else if (LIST_ITEM.test(line)) {
      items.push(line.trim());
      inItem = true;
    } else if (inItem && (!previousBlank || /^\s/.test(line))) {
      items[items.length - 1] += ` ${line.trim()}`;
    } else {
      const last = paragraphs[paragraphs.length - 1];
      if (!inItem && !previousBlank && last !== undefined && last.after === items.length) last.text += ` ${line.trim()}`;
      else paragraphs.push({ after: items.length, text: line.trim() });
      inItem = false;
    }
    previousBlank = blank;
  }
  return {
    lines: items.map(parseLine),
    strays: paragraphs.filter((paragraph) => paragraph.after > 0 && paragraph.after < items.length).map((paragraph) => paragraph.text),
  };
}

/**
 * A record as text to search: all of it, and without the parts that say what
 * it does not prove.
 *
 * Those parts are the sections under a heading that says so, and whatever
 * says of something that it was not validated, not run, not started and the
 * like:
 *
 *   - a table row, as a whole: a table of open items names the item in one
 *     cell and says "Not validated" in the next;
 *   - a list item, as a whole, with the lines that continue it;
 *   - a sentence of a paragraph, wherever the record's lines break in it;
 *   - the list a paragraph opens, when the paragraph ends in a colon and its
 *     last sentence says so ("Not run in these two steps either:").
 */
function evidenceRecord(markdown: string): EvidenceRecord {
  const proven: string[] = [];
  let title = "";
  let skipping = 0;
  let fenced = false;
  let block: string[] = [];
  /** True while the list items that follow belong to a paragraph that says "not ...:". */
  let opened = false;
  const close = (): void => {
    if (block.length === 0) return;
    const said = oneSpace(block.join(" "));
    const item = LIST_ITEM.test(block[0]);
    if (item) {
      if (!opened && !NOT_PROVEN.test(said)) proven.push(said);
    } else if (/^\s*(\||```|~~~)/.test(block[0])) {
      // A table row, or a fenced block.
      if (!NOT_PROVEN.test(said)) proven.push(said);
      opened = false;
    } else {
      const sentences = said.split(SENTENCE_END);
      proven.push(...sentences.filter((sentence) => !NOT_PROVEN.test(sentence)));
      opened = said.endsWith(":") && NOT_PROVEN.test(sentences[sentences.length - 1]);
    }
    block = [];
  };
  for (const line of markdown.split("\n")) {
    const fence = /^\s*(```|~~~)/.test(line);
    // What stood before a fence that opens is a block of its own.
    if (fence && !fenced) close();
    if (fence) fenced = !fenced;
    const heading = fenced || fence ? null : /^(#{1,6}) +(.+?)\s*$/.exec(line);
    if (heading) {
      close();
      opened = false;
      const level = heading[1].length;
      if (level === 1 && title === "") title = heading[2];
      if (skipping > 0 && level <= skipping) skipping = 0;
      if (skipping === 0 && NOT_PROVEN_HEADING.test(heading[2])) skipping = level;
    }
    if (skipping > 0) continue;
    if (fence || fenced) {
      block.push(line);
      // The fence that closes ends the block.
      if (fence && !fenced) close();
    } else if (heading) {
      proven.push(line);
    } else if (line.trim() === "") {
      close();
    } else if (/^\s*\|/.test(line)) {
      // A table row is a block of its own.
      close();
      block.push(line);
      close();
    } else {
      if (LIST_ITEM.test(line)) close();
      block.push(line);
    }
  }
  close();
  return { whole: oneSpace(markdown), proven: oneSpace(proven.join("\n")), title };
}

/** The figures a line prints, outside code spans and outside its citation. */
function figuresOf(claim: string): string[] {
  return claim.replace(/`[^`]*`/g, " ").match(/\d+(?:,\d{3})*(?:\.\d+)?/g) ?? [];
}

function holdsFigure(text: string, figure: string): boolean {
  // Read as it is written: every character a pattern takes for more than itself is escaped, the backslash included.
  const literal = figure.replace(/[\\^$.*+?()[\]{}|]/g, "\\$&");
  return new RegExp(`(?<![\\d.,])${literal}(?![\\d]|[.,]\\d)`).test(text);
}

/** What is wrong with the list against the records. Empty when every line rests on what it cites, and on that alone. */
function problems(list: List, recordOf: (file: string) => EvidenceRecord | undefined): string[] {
  const found: string[] = [];
  const nameOf = (text: string): string => `"${text.slice(0, 48)}..."`;
  for (const stray of list.strays) {
    found.push(`${nameOf(stray)} stands between two lines of the list and is no line of it`);
  }
  /** Every passage a line rests on, with the line that cited it first. */
  const restedOn: Array<{ file: string; passage: string; line: number }> = [];
  for (const [index, line] of list.lines.entries()) {
    const name = nameOf(line.text);
    if (line.anchors.length === 0) {
      found.push(`${name} names no record and passage`);
      continue;
    }
    if (line.malformed !== undefined) {
      found.push(`${name} does not end with its record and passage and a full stop: ${line.malformed}`);
    }
    if (/\bRecord: \[/.test(line.claim)) {
      found.push(`${name} names records in more than one place`);
    }
    const cited: EvidenceRecord[] = [];
    for (const anchor of line.anchors) {
      const record = recordOf(anchor.file);
      if (record === undefined) {
        found.push(`${name} cites ${anchor.file}, which is not an evidence record`);
        continue;
      }
      cited.push(record);
      const called = wordsOf(record.title);
      const label = wordsOf(anchor.label);
      if (label.length === 0 || !label.every((word) => called.includes(word))) {
        found.push(`${name} calls ${anchor.file} "${anchor.label}", which are not words of its title, "${record.title}"`);
      }
      const passage = oneSpace(anchor.passage);
      if (wordsOf(passage).length < PASSAGE_WORDS) {
        found.push(`${name} cites a passage of fewer than ${PASSAGE_WORDS} words: ${anchor.passage}`);
      } else if (!record.whole.includes(passage)) {
        found.push(`${name} cites a passage that is not in ${anchor.file}: ${anchor.passage}`);
      } else if (!record.proven.includes(passage)) {
        found.push(`${name} cites a passage that ${anchor.file} lists as not validated: ${anchor.passage}`);
      }
      // An anchor belongs to one line. A passage that holds another line's, or is held by it, is the same anchor.
      const taken = restedOn.find(
        (other) => other.line !== index && other.file === anchor.file && (other.passage.includes(passage) || passage.includes(other.passage)),
      );
      if (taken !== undefined) {
        found.push(`${name} rests on the passage ${nameOf(list.lines[taken.line].text)} already rests on: ${anchor.passage}`);
      }
      restedOn.push({ file: anchor.file, passage, line: index });
    }
    for (const figure of figuresOf(line.claim)) {
      if (!cited.some((record) => holdsFigure(record.proven, figure))) {
        found.push(`${name} prints the figure ${figure}, which is in no record it cites`);
      }
    }
  }
  return found;
}

/** The commits a text names: abbreviated ids in code spans, each once. */
function commitsOf(text: string): string[] {
  return [...new Set([...text.matchAll(COMMIT)].map((match) => match[1]))];
}

/**
 * What is wrong with what the list says about builds. Empty when every line
 * names the commit whose build its run was made on, and a record the line
 * cites names that commit too; or says that its record names no commit, and
 * no record it cites names one.
 *
 * A commit counts as named by a record only where the record proves
 * something: one that stands only in a part that says what was not validated
 * is the build of no validation.
 */
function buildProblems(list: List, recordOf: (file: string) => EvidenceRecord | undefined): string[] {
  const found: string[] = [];
  for (const line of list.lines) {
    const name = `"${line.text.slice(0, 48)}..."`;
    const cited = line.anchors
      .map((anchor) => recordOf(anchor.file))
      .filter((record): record is EvidenceRecord => record !== undefined);
    const named = commitsOf(line.claim);
    if (named.length === 0) {
      if (!NAMES_NO_COMMIT.test(line.claim)) {
        found.push(`${name} does not name the commit whose build it was validated on`);
      } else if (cited.some((record) => commitsOf(record.proven).length > 0)) {
        found.push(`${name} says that its record names no commit, and a record it cites names one`);
      }
      continue;
    }
    for (const commit of named) {
      if (!cited.some((record) => commitsOf(record.proven).includes(commit))) {
        found.push(`${name} names the build of commit ${commit}, which no record it cites names`);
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
  const list = validatedList(section);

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
      ["the build that was validated", PUBLISHED_BUILD],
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

  test("every line of the validated list carries its own record and passage, and rests on it", () => {
    expect(list.lines.length).toBeGreaterThanOrEqual(8);
    expect(problems(list, repositoryRecord)).toEqual([]);
  });

  test("every line of the validated list names the commit whose build its run was made on", () => {
    expect(buildProblems(list, repositoryRecord)).toEqual([]);
    // The build the branch publishes is named in the bounds. The latest record names it
    // too, and lines of the list are of that build.
    const published = PUBLISHED_BUILD.exec(section)?.[1];
    expect(published).toBeDefined();
    expect(commitsOf(repositoryRecord(REQUIRED_RECORDS[1])!.proven)).toContain(published);
    expect(list.lines.filter((line) => commitsOf(line.claim).includes(published!)).length).toBeGreaterThan(0);
  });

  test("keeps the rules of a public repository", () => {
    const emDash = String.fromCharCode(0x2014);
    expect(section.includes(emDash)).toBe(false);
    expect(section).not.toMatch(/(?<!\d)\d{12}(?!\d)/);
  });
});

describe("the check itself", () => {
  // A record of several parts, as the repository's records have them.
  const sample = evidenceRecord(
    [
      "# A sample, the edge module: live evidence",
      "",
      "The edge module passed 10 of 10. The first refusal came after",
      "46.4 seconds, and 1,200 requests were sent.",
      "",
      "The sweeper does not run under the containment role, and the probes show it.",
      "",
      "A contain by a federated responder on the second environment",
      "was not run: the cell holds no containment stage. The first",
      "environment kept its own containment stage throughout.",
      "",
      "Not run in the second step either, and so not proven:",
      "",
      "- The opt-out of the scoped reads of a tenant.",
      "- A portal against a cell of the earlier release.",
      "",
      "The modules ran through the distribution afterwards.",
      "",
      "| Item | State now |",
      "| --- | --- |",
      "| The sweeper runs under the same role as the containment function | Closed. The sweeper has a role of its own |",
      "| A Runtime with thousands of live sessions was contained | Not validated. A live module exists |",
      "",
      "## Not validated yet",
      "",
      "- A Runtime with thousands of live sessions.",
      "",
      "## Residue",
      "",
      "Nothing was left behind by the run.",
    ].join("\n"),
  );
  const FILE = "docs/evidence/sample.md";
  const recordOf = (file: string): EvidenceRecord | undefined => (file === FILE ? sample : undefined);
  const cite = (passage: string, file = FILE, label = "the edge module"): string => ` Record: [${label}](${file}), "${passage}".`;
  const check = (text: string): string[] => problems({ lines: [parseLine(text)], strays: [] }, recordOf);
  /** A subsection as the README has it: the bounds, the paragraph that opens the list, and what follows it. */
  const section = (...after: string[]): string =>
    ["### A subsection", "", "- **A bound.** It bounds every line below.", "", `${LIST_LEAD} Each line ends with its record.`, "", ...after].join("\n");
  const checkSection = (...after: string[]): string[] => problems(validatedList(section(...after)), recordOf);
  const EDGE = `- **Edge.** 10 of 10, first refused after 46.4 seconds.${cite("The first refusal came after 46.4 seconds")}`;
  const RESIDUE = `- **Residue.** None.${cite("Nothing was left behind by the run.")}`;
  const PLANTED = "- **Sign-in.** Microsoft Entra ID sign-in was validated live.";

  test("accepts a line that rests on its record, across a line break of the record", () => {
    expect(check(EDGE)).toEqual([]);
    expect(check(RESIDUE)).toEqual([]);
    expect(checkSection(EDGE, RESIDUE)).toEqual([]);
    expect(sample.title).toBe("A sample, the edge module: live evidence");
  });

  test("reports a line that names no record and passage", () => {
    expect(check("- **Edge.** The edge module passed.")).toEqual([expect.stringContaining("names no record and passage")]);
    expect(checkSection(EDGE, PLANTED, RESIDUE)).toEqual([expect.stringContaining('"- **Sign-in.** Microsoft Entra ID sign-in was va..." names no record and passage')]);
  });

  test("reads every list item to the end of the subsection as a line: after a blank line, under another item, with any marker", () => {
    // After one blank line, which renders as the same list.
    expect(checkSection(EDGE, "", PLANTED)).toEqual([expect.stringContaining("Microsoft Entra ID sign-in")]);
    expect(checkSection(EDGE, "", PLANTED)).toEqual([expect.stringContaining("names no record and passage")]);
    // Under another item, and a line of the list after that item.
    expect(checkSection(EDGE, `  ${PLANTED}`, RESIDUE)).toEqual([expect.stringContaining("names no record and passage")]);
    expect(checkSection(EDGE, `  ${RESIDUE}`, PLANTED)).toEqual([expect.stringContaining("names no record and passage")]);
    // With another marker.
    for (const marker of ["*", "+", "1.", "2)"]) {
      expect(checkSection(EDGE, PLANTED.replace(/^-/, marker))).toEqual([expect.stringContaining("names no record and passage")]);
    }
    // After a paragraph that closes the list, and under a heading inside the subsection.
    expect(checkSection(EDGE, "", "What the records hold is listed above.", "", PLANTED)).toEqual(
      expect.arrayContaining([expect.stringContaining("names no record and passage")]),
    );
    expect(checkSection(EDGE, "", "#### More", "", PLANTED)).toEqual(expect.arrayContaining([expect.stringContaining("names no record and passage")]));
    // Twins: the same shapes with lines that carry their record. A list written with a blank
    // line between its items is the same list, and an item under an item with its own record
    // is a line like any other.
    expect(checkSection(EDGE, "", RESIDUE)).toEqual([]);
    expect(checkSection(EDGE, `  ${RESIDUE}`)).toEqual([]);
    expect(checkSection(EDGE.replace(/^-/, "*"), RESIDUE.replace(/^-/, "1."))).toEqual([]);
    expect(validatedList(section(EDGE, "", `  ${RESIDUE}`, "", RESIDUE.replace("None", "Nothing"))).lines).toHaveLength(3);
    // The bounds above the opening paragraph are not lines of the list.
    expect(validatedList(section(EDGE)).lines.map((line) => line.text)).toEqual([EDGE]);
  });

  test("reports a line that says more after its record and passage", () => {
    const more = [expect.stringContaining("does not end with its record and passage and a full stop")];
    // A sentence after the citation, with a figure no record holds, or with none.
    expect(check(`${EDGE} A second flood of 500 requests was refused as well.`)).toEqual(more);
    expect(check(`${EDGE} Microsoft Entra ID sign-in passed too.`)).toEqual(more);
    // The same on a line that continues the item, indented or not.
    expect(checkSection(EDGE, "  Microsoft Entra ID sign-in passed too.")).toEqual(more);
    expect(checkSection(EDGE, "Microsoft Entra ID sign-in passed too.")).toEqual(more);
    // A sentence that itself ends as a citation does: with a quotation mark and a full stop.
    expect(check(`${EDGE} The record says "passed".`)).toEqual(more);
    // Words between two records, and no full stop at the end.
    expect(check(`${EDGE.slice(0, -1)} and, for Entra ID, [the edge module](${FILE}), "Nothing was left behind by the run.".`)).toEqual(more);
    expect(check(EDGE.slice(0, -1))).toEqual(more);
    // A second citation in the middle of the line.
    expect(check(`- **Edge.** 10 of 10.${cite("The edge module passed 10 of 10.")} Entra ID too.${cite("Nothing was left behind by the run.")}`)).toEqual([
      expect.stringContaining("names records in more than one place"),
    ]);
    // Twins: a line wrapped over two lines whose second line holds the citation, and a line with two records.
    const [claim, citation] = [EDGE.slice(0, EDGE.indexOf(" Record: ")), EDGE.slice(EDGE.indexOf(" Record: ") + 1)];
    expect(checkSection(claim, `  ${citation}`)).toEqual([]);
    expect(checkSection(claim, citation)).toEqual([]);
    expect(check(`${EDGE.slice(0, -1)}; [the edge module](${FILE}), "Nothing was left behind by the run.".`)).toEqual([]);
  });

  test("reports text between two lines of the list that is no line of it", () => {
    const stray = "Microsoft Entra ID sign-in was validated live as well.";
    expect(checkSection(EDGE, "", stray, "", RESIDUE)).toEqual([
      expect.stringContaining('"Microsoft Entra ID sign-in was validated live as..." stands between two lines of the list and is no line of it'),
    ]);
    expect(checkSection(EDGE, "", "| Sign-in | Validated |", "", RESIDUE)).toEqual([expect.stringContaining("stands between two lines of the list")]);
    expect(checkSection(EDGE, "", "#### Sign-in: validated", "", RESIDUE)).toEqual([expect.stringContaining("stands between two lines of the list")]);
    // Twin: what closes the subsection after the last line is no line of the list and is not read as one.
    expect(checkSection(EDGE, RESIDUE, "", "Of the seven conditions, these records hold three.")).toEqual([]);
    expect(validatedList(section(EDGE, RESIDUE, "", "Of the seven conditions,", "these records hold three.")).strays).toEqual([]);
  });

  test("reports a record that is not an evidence record, or is called by words that are not its title's", () => {
    const found = check(`- **Edge.** Passed.${cite("The edge module passed", "docs/AGENT_FACTORY_PORTAL.md")}`);
    expect(found).toEqual([expect.stringContaining("is not an evidence record")]);
    expect(repositoryRecord("docs/AGENT_FACTORY_PORTAL.md")).toBeUndefined();
    expect(repositoryRecord("docs/evidence/no-such-record.md")).toBeUndefined();
    // What a record is called is not a place for a claim.
    expect(check(`- **Edge.** Passed.${cite("The edge module passed 10 of 10.", FILE, "the edge module, where Entra ID sign-in passed")}`)).toEqual([
      expect.stringContaining("which are not words of its title"),
    ]);
    expect(check(`- **Edge.** Passed.${cite("The edge module passed 10 of 10.", FILE, "...")}`)).toEqual([expect.stringContaining("which are not words of its title")]);
    // Twins: words of the title, in any order and case.
    expect(check(`- **Edge.** Passed.${cite("The edge module passed 10 of 10.", FILE, "Live evidence: the sample")}`)).toEqual([]);
  });

  test("reports a passage the record does not hold, and one that is too short to be a passage", () => {
    const found = check(`- **Sign-in.** Validated.${cite("Microsoft Entra ID sign-in passed")}`);
    expect(found).toEqual([expect.stringContaining("is not in docs/evidence/sample.md")]);
    for (const short of ["passed", "10 of 10", "Nothing was left"]) {
      expect(check(`- **Edge.** Passed.${cite(short)}`)).toEqual([expect.stringContaining("cites a passage of fewer than 4 words")]);
    }
    // Twin: four words of the record.
    expect(check(`- **Edge.** Passed.${cite("Nothing was left behind")}`)).toEqual([]);
  });

  test("reports a passage that the record lists as not validated", () => {
    const unproven = [expect.stringContaining("lists as not validated")];
    // Under a heading that says so.
    expect(check(`- **Scale.** Validated.${cite("A Runtime with thousands of live sessions.")}`)).toEqual(unproven);
    // In a table row that says so in another cell, outside any such heading.
    expect(check(`- **Scale.** Validated.${cite("A Runtime with thousands of live sessions was contained")}`)).toEqual(unproven);
    expect(check(`- **Scale.** Validated.${cite("A live module exists")}`)).toEqual(unproven);
    // In a sentence that says so on another line of the record than the passage stands on.
    expect(check(`- **Federated.** Contained.${cite("A contain by a federated responder on the second environment")}`)).toEqual(unproven);
    expect(check(`- **Federated.** Contained.${cite("the cell holds no containment stage")}`)).toEqual(unproven);
    // In the list such a paragraph opens.
    expect(check(`- **Opt-out.** Validated.${cite("The opt-out of the scoped reads of a tenant.")}`)).toEqual(unproven);
    expect(check(`- **Upgrade.** Validated.${cite("A portal against a cell of the earlier release.")}`)).toEqual(unproven);
    // Twins: the row beside it that says "Closed", the next sentence of the same paragraph,
    // the paragraph after that list, and a sentence in which "not run" says what something does.
    expect(check(`- **Sweeper.** Its own role.${cite("The sweeper has a role of its own")}`)).toEqual([]);
    expect(check(`- **First environment.** Kept.${cite("The first environment kept its own containment stage throughout.")}`)).toEqual([]);
    expect(check(`- **Regression.** Passed.${cite("The modules ran through the distribution afterwards.")}`)).toEqual([]);
    expect(check(`- **Sweeper.** Its own role.${cite("The sweeper does not run under the containment role")}`)).toEqual([]);
    // Every passage reported above is in the record: it is where it stands that refuses it.
    for (const passage of ["A Runtime with thousands of live sessions was contained", "the cell holds no containment stage", "The opt-out of the scoped reads of a tenant."]) {
      expect(sample.whole).toContain(passage);
      expect(sample.proven).not.toContain(passage);
    }
  });

  test("reports two lines that rest on the same passage", () => {
    const again = `- **Sign-in.** Microsoft Entra ID sign-in passed.${cite("The first refusal came after 46.4 seconds")}`;
    expect(checkSection(EDGE, again)).toEqual([
      expect.stringContaining('rests on the passage "- **Edge.** 10 of 10, first refused after 46.4 s..." already rests on'),
    ]);
    // A part of the passage another line rests on is the same anchor, whichever line comes first.
    const part = `- **Sign-in.** Microsoft Entra ID sign-in passed.${cite("refusal came after 46.4 seconds")}`;
    expect(checkSection(EDGE, part)).toEqual([expect.stringContaining("already rests on: refusal came after 46.4 seconds")]);
    expect(checkSection(part, EDGE)).toEqual([expect.stringContaining("already rests on: The first refusal came after 46.4 seconds")]);
    // Two lines that begin alike are still two lines.
    expect(checkSection(EDGE, EDGE)).toEqual([expect.stringContaining("already rests on")]);
    // Twins: the same two lines, each with a passage of its own, and one line naming a record twice for two passages.
    expect(checkSection(EDGE, RESIDUE)).toEqual([]);
    expect(check(`${EDGE.slice(0, -1)}; [the edge module](${FILE}), "1,200 requests were sent".`)).toEqual([]);
  });

  test("reports a figure that the cited record does not hold", () => {
    const edge = cite("The edge module passed 10 of 10.");
    expect(check(`- **Edge.** 11 of 10.${edge}`)).toEqual([expect.stringContaining("the figure 11")]);
    // A figure is compared whole: 46 is not 46.4, and 200 is not 1,200.
    expect(check(`- **Edge.** After 46 seconds.${edge}`)).toEqual([expect.stringContaining("the figure 46")]);
    expect(check(`- **Edge.** 200 requests.${edge}`)).toEqual([expect.stringContaining("the figure 200")]);
    expect(check(`- **Edge.** 1,200 requests.${edge}`)).toEqual([]);
    // A figure inside a code span is a name, not a count, and neither is the number of a numbered item.
    expect(check(`- **Edge.** In \`eu-west-1\`, 10 of 10.${edge}`)).toEqual([]);
    expect(check(`7. **Edge.** 10 of 10.${edge}`)).toEqual([]);
    expect(check(`7. **Edge.** 7 of 10.${edge}`)).toEqual([expect.stringContaining("the figure 7")]);
    // A figure on a line that continues the item is a figure of the item.
    const [claim, citation] = [EDGE.slice(0, EDGE.indexOf(" Record: ")), EDGE.slice(EDGE.indexOf(" Record: ") + 1)];
    expect(checkSection(claim, "  A second flood of 500 requests was refused.", `  ${citation}`)).toEqual([expect.stringContaining("the figure 500")]);
  });

  test("reports a line that does not name the build it was validated on, or names one its record does not", () => {
    // A record that names the commit of its build, and one of an earlier release that names none.
    const named = evidenceRecord(
      [
        "# A sample, the edge module: live evidence",
        "",
        "The build of commit `abcdefa` was deployed, and the edge module",
        "passed 10 of 10 on it.",
        "",
        "## Not validated yet",
        "",
        "- The edge module on the build of commit `fedcbaf`.",
      ].join("\n"),
    );
    const unnamed = evidenceRecord(["# A sample, the first milestone: live evidence", "", "The edge module passed 10 of 10 on the first release."].join("\n"));
    const EARLIER = "docs/evidence/earlier.md";
    const records = (file: string): EvidenceRecord | undefined => (file === FILE ? named : file === EARLIER ? unnamed : undefined);
    const builds = (...lines: string[]): string[] => buildProblems({ lines: lines.map(parseLine), strays: [] }, records);
    const onIt = cite("the edge module passed 10 of 10 on it");
    const first = cite("The edge module passed 10 of 10 on the first release.", EARLIER, "the first milestone");
    const GOOD = `- **Edge.** On the build of commit \`abcdefa\`: 10 of 10.${onIt}`;
    const unnamedBuild = [expect.stringContaining("does not name the commit whose build it was validated on")];

    // No build at all, a release in words, and a commit that is not in a code span.
    expect(builds(`- **Edge.** 10 of 10.${onIt}`)).toEqual(unnamedBuild);
    expect(builds(`- **Edge.** On this release: 10 of 10.${onIt}`)).toEqual(unnamedBuild);
    expect(builds(`- **Edge.** On the build of commit abcdefa: 10 of 10.${onIt}`)).toEqual(unnamedBuild);
    // A build the cited record does not name, alone and beside one it names.
    expect(builds(`- **Edge.** On the build of commit \`0123456\`: 10 of 10.${onIt}`)).toEqual([
      expect.stringContaining("names the build of commit 0123456, which no record it cites names"),
    ]);
    expect(builds(`- **Edge.** On the builds of commits \`abcdefa\` and \`0123456\`: 10 of 10.${onIt}`)).toEqual([expect.stringContaining("commit 0123456")]);
    // A commit the record names only where it says what was not validated is the build of no validation.
    expect(named.whole).toContain("`fedcbaf`");
    expect(builds(`- **Edge.** On the build of commit \`fedcbaf\`: 10 of 10.${onIt}`)).toEqual([expect.stringContaining("commit fedcbaf, which no record it cites names")]);
    // A record that names no commit: the line has to say so, and may say so of such a record only.
    expect(builds(`- **Edge.** On the first release: 10 of 10.${first}`)).toEqual(unnamedBuild);
    expect(builds(`- **Edge.** On a release whose record names no commit: 10 of 10.${onIt}`)).toEqual([
      expect.stringContaining("says that its record names no commit, and a record it cites names one"),
    ]);
    // Each line answers for itself: a good line beside a line without a build.
    expect(builds(GOOD, `- **Edge.** 10 of 10.${onIt}`)).toEqual(unnamedBuild);

    // Twins: the build the record names, in a code span; two records, one of which names the
    // build; and a line that says of a record without a commit that it names none.
    expect(builds(GOOD)).toEqual([]);
    expect(builds(`${GOOD.slice(0, -1)}; [the first milestone](${EARLIER}), "The edge module passed 10 of 10 on the first release.".`)).toEqual([]);
    expect(builds(`- **Edge.** On the first release, whose record names no commit: 10 of 10.${first}`)).toEqual([]);
    expect(builds(GOOD, `- **Edge.** On the first release, whose record names no commit: 10 of 10.${first}`)).toEqual([]);
    // What a code span holds besides a commit is not taken for one.
    expect(commitsOf("In `eu-west-1`, `Enabled`, with `finops`, 10 of 10, on abcdefa and `abcdef`.")).toEqual([]);
    expect(commitsOf("On `abcdefa`, then on `0123456`, then on `abcdefa` again.")).toEqual(["abcdefa", "0123456"]);
  });
});
