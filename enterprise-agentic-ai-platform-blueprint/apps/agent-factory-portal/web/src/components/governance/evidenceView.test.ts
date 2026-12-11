// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { describe, expect, it } from 'vitest';
import contractSrc from '../../../API_CONTRACT.md?raw';
import readmeSrc from '../../../README.md?raw';
import docsSrc from '../Documentation.tsx?raw';
import downloadSrc from './EvidenceDownload.tsx?raw';
import {
  EVIDENCE_CONTENTS,
  EVIDENCE_DATA_ACCESS_NOTE,
  EVIDENCE_FAILED,
  EVIDENCE_NEVER_NOTE,
  EVIDENCE_NOTE,
  EVIDENCE_OTHER_FIELDS,
  EVIDENCE_POSTURE_NOTE,
  EVIDENCE_SHOWN_NOTE,
  EVIDENCE_SECTIONS,
} from './evidenceView';

// The API's own model of the document, when it is in the tree beside the front end.
const apiSources = import.meta.glob('../../../../api/portal_api/models/evidence.py', { query: '?raw', import: 'default', eager: true }) as Record<string, string>;
const model = Object.values(apiSources)[0] ?? '';

/** The fields a class of the API's model declares, in their order: its `    name: type` lines, up to the next top-level statement. */
function fieldsOf(source: string, className: string): string[] {
  const start = source.indexOf(`\nclass ${className}(BaseModel):`);
  if (start < 0) return [];
  const fields: string[] = [];
  for (const line of source.slice(start + 1).split('\n').slice(1)) {
    if (/^\S/.test(line)) break;
    const found = /^ {4}([a-z_][a-z0-9_]*)\s*:/.exec(line);
    if (found) fields.push(found[1]);
  }
  return fields;
}

const sectionFields = EVIDENCE_SECTIONS.map((section) => section.field);

describe('the sections of the evidence document', () => {
  it('are the ones the front end names, the security posture and the data access among them', () => {
    expect(sectionFields).toEqual(['agent', 'registration', 'decisions', 'reviews', 'containment', 'risk', 'policy', 'release', 'posture', 'data_access', 'limitations']);
    expect([...EVIDENCE_OTHER_FIELDS]).toEqual(['schema_version', 'generated_at', 'generated_by', 'portal_environment', 'decisions_truncated']);
  });

  it('reads the fields of a model class, and no further than the class', () => {
    const sample = ['"""Doc."""', '', 'class First(BaseModel):', '    one: str', '    # two: not this one', '    three: int | None = None  # a note: with a colon', '', '', 'class Second(BaseModel):', '    four: str', ''].join('\n');
    expect(fieldsOf(sample, 'First')).toEqual(['one', 'three']);
    expect(fieldsOf(sample, 'Second')).toEqual(['four']);
    expect(fieldsOf(sample, 'Third')).toEqual([]);
  });

  it.skipIf(model === '')('are the API’s: every field of its document is a section named here, or one of the fields about the document itself', () => {
    const fields = fieldsOf(model, 'AgentEvidence');
    expect(fields.length).toBeGreaterThan(10);
    const others: readonly string[] = EVIDENCE_OTHER_FIELDS;
    // A section the API adds fails here until the note and the Documentation page name it.
    expect(fields.filter((field) => !others.includes(field))).toEqual(sectionFields);
    for (const field of others) expect(fields).toContain(field);
  });

  it.skipIf(model === '')('do not hold what the front end says is never in the document: the role and the container image', () => {
    const runtime = fieldsOf(model, 'EvidencePostureRuntime');
    expect(runtime.length).toBeGreaterThan(0);
    expect(runtime).not.toContain('role_arn');
    expect(runtime).not.toContain('container_image');
    const observed = fieldsOf(model, 'EvidenceObservedData');
    expect(observed).toContain('stores');
    expect(observed).not.toContain('role_arn');
    // Both sections say whether the detail is in them for this caller.
    expect(fieldsOf(model, 'EvidencePosture')).toContain('details_shown');
    expect(fieldsOf(model, 'EvidenceDataAccess')).toContain('details_shown');
  });
});

describe('what the front end says the document holds', () => {
  it('names every section, in the document’s order', () => {
    let from = 0;
    for (const section of EVIDENCE_SECTIONS) {
      const at = EVIDENCE_CONTENTS.indexOf(section.words, from);
      expect(at, section.field).toBeGreaterThanOrEqual(0);
      from = at + section.words.length;
    }
    expect(EVIDENCE_CONTENTS).toBe(
      'the agent, its registration and decisions, reviews, containment, risk, tool gateway policy hashes, the latest release, security posture, data access, and what could not be read',
    );
  });

  it('says under the button what the document is, and that two of its sections hold what the caller is shown', () => {
    expect(EVIDENCE_NOTE).toBe(
      'One JSON document for an auditor: the agent, its registration and decisions, reviews, containment, risk, tool gateway policy hashes, the latest release, security posture, data access, and what could not be read. ' +
        'The findings of the security services and the names of the data stores are in the document only if you are shown them on the agent’s tabs.',
    );
    expect(EVIDENCE_NOTE).toBe(`One JSON document for an auditor: ${EVIDENCE_CONTENTS}. ${EVIDENCE_SHOWN_NOTE}`);
  });

  it('names no role: who is shown the findings and the stores is said on the two tabs', () => {
    // The API decides it by role, and for an approver by the agent's tenant: no list of roles is repeated here.
    for (const text of [EVIDENCE_NOTE, EVIDENCE_SHOWN_NOTE, EVIDENCE_POSTURE_NOTE, EVIDENCE_DATA_ACCESS_NOTE, EVIDENCE_NEVER_NOTE]) {
      expect(text).not.toMatch(/\b(security|platform|SRE|approver|developer) (role|roles)\b/i);
      expect(text).not.toMatch(/security, platform/i);
      expect(text).not.toMatch(/your role/i);
    }
    expect(EVIDENCE_SHOWN_NOTE).toContain('only if you are shown them on the agent’s tabs');
  });

  it('says what the two sections hold and what is never in the document', () => {
    expect(EVIDENCE_POSTURE_NOTE).toBe(
      'The security posture section holds the state and the counts of each security service, what was read of the Runtime itself and the risk reasons that rest on these reads.',
    );
    expect(EVIDENCE_DATA_ACCESS_NOTE).toBe(
      'The data access section holds what the registration declares about data beside what the role the Runtime runs as can reach, the differences between the two, and what was not evaluated.',
    );
    expect(EVIDENCE_NEVER_NOTE).toBe(
      'Of a finding the document holds the id, type, title, severity and status, never the body. The role the Runtime runs as, its container image, the text of a policy and anything from inside a data store are never in the document.',
    );
  });

  it('ends every sentence, so that they can stand one after the other', () => {
    for (const text of [EVIDENCE_NOTE, EVIDENCE_SHOWN_NOTE, EVIDENCE_POSTURE_NOTE, EVIDENCE_DATA_ACCESS_NOTE, EVIDENCE_NEVER_NOTE, EVIDENCE_FAILED]) {
      expect(text.endsWith('.')).toBe(true);
      expect(text).not.toMatch(/\.\.|\s\s/);
    }
    expect(EVIDENCE_FAILED).toBe('The evidence could not be downloaded.');
  });
});

describe('where it is said (source text)', () => {
  it('is said under the button from the shared wording, not written into the component', () => {
    expect(downloadSrc).toContain("import { EVIDENCE_FAILED, EVIDENCE_NOTE } from './evidenceView';");
    expect(downloadSrc).toContain('<p id="evidence-note" className="text-xs text-slate-600 mt-1">{EVIDENCE_NOTE}</p>');
    expect(downloadSrc).toContain('aria-describedby="evidence-note"');
    expect(downloadSrc).not.toMatch(/One JSON document|policy hashes/);
  });

  it('is said on the Documentation page from the same wording, with what the two sections hold', () => {
    expect(docsSrc).toContain(
      "import { EVIDENCE_CONTENTS, EVIDENCE_DATA_ACCESS_NOTE, EVIDENCE_NEVER_NOTE, EVIDENCE_POSTURE_NOTE, EVIDENCE_SHOWN_NOTE } from './governance/evidenceView';",
    );
    expect(docsSrc).toContain('{EVIDENCE_CONTENTS}. {EVIDENCE_POSTURE_NOTE} {EVIDENCE_DATA_ACCESS_NOTE} {EVIDENCE_SHOWN_NOTE} {EVIDENCE_NEVER_NOTE}');
    // The list is not written into the page a second time.
    expect(docsSrc).not.toMatch(/policy hashes/);
  });

  it('is said the same way in the front end’s own documents', () => {
    const flat = (text: string) => text.replace(/\s+/g, ' ');
    expect(flat(readmeSrc)).toContain(EVIDENCE_CONTENTS);
    expect(flat(readmeSrc)).toContain("only if the person who downloads is shown them on the agent's tabs");
    expect(flat(contractSrc)).toContain(EVIDENCE_CONTENTS);
    expect(flat(contractSrc)).toContain('`src/components/governance/evidenceView.ts`');
  });
});
