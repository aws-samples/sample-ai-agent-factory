// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0

/**
 * What the evidence document of an agent holds, in words.
 *
 * The API makes the document (`AgentEvidence` in `portal_api/models/evidence.py`) and the
 * portal saves it as it arrives, without reading it. These sentences are the one place where
 * the front end says what is in it: the note under "Download evidence" and the Documentation
 * page are both made from them. A test holds `EVIDENCE_SECTIONS` equal to the sections of the
 * API's model, so a section that is added there is named here.
 *
 * Pure, so the wording is unit tested.
 */

/**
 * The sections of the document, by the name of their field and in the document's order, each
 * with the words that name it in a sentence.
 */
export const EVIDENCE_SECTIONS = [
  { field: 'agent', words: 'the agent' },
  { field: 'registration', words: 'its registration' },
  { field: 'decisions', words: 'decisions' },
  { field: 'reviews', words: 'reviews' },
  { field: 'containment', words: 'containment' },
  { field: 'risk', words: 'risk' },
  { field: 'policy', words: 'tool gateway policy hashes' },
  { field: 'release', words: 'the latest release' },
  { field: 'posture', words: 'security posture' },
  { field: 'data_access', words: 'data access' },
  { field: 'limitations', words: 'what could not be read' },
] as const;

/** The fields of the document that are not a section: who made it, when and where, and one flag. */
export const EVIDENCE_OTHER_FIELDS = ['schema_version', 'generated_at', 'generated_by', 'portal_environment', 'decisions_truncated'] as const;

/** Every section, as the end of a sentence that begins "one JSON document ...:". */
export const EVIDENCE_CONTENTS =
  'the agent, its registration and decisions, reviews, containment, risk, tool gateway policy hashes, the latest release, security posture, data access, and what could not be read';

/**
 * The two sections that were added last are cut to what the person who downloads is shown, as
 * the two tabs are. The document holds no more than the tabs show that person, and it leaves
 * out the role the Runtime runs as and the container image, whoever asks. Who is shown what
 * is said on the tabs, not here: the API decides it by role, and for some roles by the
 * agent's tenant, so the sentence names neither.
 */
export const EVIDENCE_SHOWN_NOTE =
  'The findings of the security services and the names of the data stores are in the document only if you are shown them on the agent’s tabs.';

/** Under the "Download evidence" button. */
export const EVIDENCE_NOTE = `One JSON document for an auditor: ${EVIDENCE_CONTENTS}. ${EVIDENCE_SHOWN_NOTE}`;

/** What the security posture section holds, for the Documentation page. */
export const EVIDENCE_POSTURE_NOTE =
  'The security posture section holds the state and the counts of each security service, what was read of the Runtime itself and the risk reasons that rest on these reads.';

/** What the data access section holds, for the Documentation page. */
export const EVIDENCE_DATA_ACCESS_NOTE =
  'The data access section holds what the registration declares about data beside what the role the Runtime runs as can reach, the differences between the two, and what was not evaluated.';

/** What is never in the document, for the Documentation page. */
export const EVIDENCE_NEVER_NOTE =
  'Of a finding the document holds the id, type, title, severity and status, never the body. The role the Runtime runs as, its container image, the text of a policy and anything from inside a data store are never in the document.';

/** Said when the download failed, before the cause. */
export const EVIDENCE_FAILED = 'The evidence could not be downloaded.';
