// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { describe, expect, it } from 'vitest';
import { API_UNREACHABLE_MESSAGE } from '../../api/client';
import { asSentence, withCause } from './sentence';

const sources = import.meta.glob('../../**/*.{ts,tsx}', { query: '?raw', import: 'default', eager: true }) as Record<string, string>;
const production = Object.entries(sources).filter(([path]) => !path.endsWith('.test.ts'));
const naming = (pattern: RegExp) => production.filter(([, text]) => pattern.test(text)).map(([path]) => path).sort();

describe('asSentence', () => {
  it('closes a text that has no closing punctuation with a full stop', () => {
    expect(asSentence('Network Error')).toBe('Network Error.');
    expect(asSentence('Request failed with status code 503')).toBe('Request failed with status code 503.');
    expect(asSentence('date_from: invalid date; limit: must be positive')).toBe('date_from: invalid date; limit: must be positive.');
    expect(asSentence('AccessDeniedException')).toBe('AccessDeniedException.');
  });

  it('leaves a text that already ends a sentence as it is', () => {
    for (const text of [
      'The caller could not be verified.',
      'Is the API deployed?',
      'Stop!',
      'Reading…',
      'The API said "not now."',
      'It was refused (403).',
      'It was refused (try again later.)',
    ]) {
      expect(asSentence(text)).toBe(text);
    }
  });

  it('trims the text, and gives nothing for nothing', () => {
    expect(asSentence('  Network Error \n')).toBe('Network Error.');
    expect(asSentence('  The caller could not be verified.  ')).toBe('The caller could not be verified.');
    expect(asSentence('')).toBe('');
    expect(asSentence('   ')).toBe('');
  });
});

describe('withCause', () => {
  const FIXED = 'The export failed.';

  it('closes a cause that is only a status, a list of fields or an error code with a full stop', () => {
    expect(withCause(FIXED, 'Request failed with status code 502')).toBe('The export failed. Request failed with status code 502.');
    expect(withCause(FIXED, 'format: must be csv or json')).toBe('The export failed. format: must be csv or json.');
    expect(withCause(FIXED, 'AccessDeniedException')).toBe('The export failed. AccessDeniedException.');
  });

  it('leaves a cause that is a sentence as it is: the twin', () => {
    expect(withCause(FIXED, 'The caller could not be verified, so nothing was read. Try again shortly.')).toBe(
      'The export failed. The caller could not be verified, so nothing was read. Try again shortly.',
    );
    expect(withCause(FIXED, API_UNREACHABLE_MESSAGE)).toBe('The export failed. The portal API could not be reached.');
    expect(withCause(FIXED, 'Is the API deployed?')).toBe('The export failed. Is the API deployed?');
  });

  it('never ends in two full stops, and never runs the two together', () => {
    for (const cause of ['Network Error', 'Network Error.', ' Network Error ', 'It was refused (403).', 'Request failed with status code 500']) {
      const text = withCause(FIXED, cause);
      expect(text).not.toMatch(/\.\.$/);
      expect(text).toMatch(/^The export failed\. \S/);
      expect(text).toMatch(/[.!?…]["'”’)\]]*$/);
    }
  });

  it('says the fixed sentence alone when there is no cause', () => {
    for (const none of [null, undefined, '', '   ', '\n']) expect(withCause(FIXED, none)).toBe(FIXED);
  });
});

describe('every place that puts a cause beside a sentence of its own (source text)', () => {
  it('finds the source files', () => {
    expect(production.length).toBeGreaterThan(40);
  });

  it.each([
    ['the shared accounts section', '../SharedAccountsCard.tsx', 'message={withCause(SHARED_ACCOUNTS_UNREAD, error)}'],
    ['the evidence download', '../governance/EvidenceDownload.tsx', "text: withCause(EVIDENCE_FAILED, errorMessage(err, ''))"],
    ['the inventory export', '../governance/AgentsList.tsx', "text: withCause(EXPORT_FAILED, errorMessage(err, ''))"],
    ['the runtime status of an agent', '../governance/agent-tabs/DeploymentTab.tsx', "{withCause(RUNTIME_UNAVAILABLE, isNotFound(runtime.cause) ? NO_RUNTIME_RECORDED : runtime.error)}"],
    ['the tools catalog of the registration form', '../../actions/RegistrationForm.tsx', '{tools.error ? withCause(TOOLS_UNREAD, tools.error) : \'The tools catalog is empty.\'}'],
    ['the golden-path catalog of the intake', '../../onboarding/Onboarding.tsx', '? withCause(CATALOG_UNREAD, catalogRead.error)'],
    ['the containment state that could not be read again', '../../actions/ContainmentTab.tsx', '{withCause(VERIFIED_UNREAD_NOTE, error)}'],
  ])('joins them with withCause on %s', (_name, file, line) => {
    expect(sources[file]).toBeDefined();
    expect(sources[file]).toContain(line);
    expect(sources[file]).toMatch(/import \{ withCause \} from '[./]+(components\/)?shared\/sentence';|import \{ withCause \} from '\.\/shared\/sentence';/);
  });

  it('keeps the fixed sentences those places say', () => {
    expect(sources['../governance/AgentsList.tsx']).toContain("const EXPORT_FAILED = 'The export failed.';");
    expect(sources['../governance/agent-tabs/DeploymentTab.tsx']).toContain("const RUNTIME_UNAVAILABLE = 'Runtime status is unavailable.';");
    expect(sources['../governance/agent-tabs/DeploymentTab.tsx']).toContain("const NO_RUNTIME_RECORDED = 'No runtime is recorded for this agent.';");
    expect(sources['../../actions/RegistrationForm.tsx']).toContain("const TOOLS_UNREAD = 'The tools catalog could not be loaded.';");
    expect(sources['../../onboarding/Onboarding.tsx']).toContain(
      "const CATALOG_UNREAD = 'The golden-path catalog could not be read, so enter the golden path and its version by hand.';",
    );
  });

  it('puts the cause first on the containment state card, closed before the sentence that follows it', () => {
    const view = sources['../../actions/containmentView.ts'];
    expect(view).toContain("import { asSentence } from '../components/shared/sentence';");
    expect(view).toContain('body: `${asSentence(detail || STATE_VIEW.unknown.body)} Whether the agent can be invoked is therefore not known.`,');
    // One helper: the view keeps no rule of its own for where a sentence ends.
    expect(view).not.toMatch(/const sentence = /);
  });

  it('writes no error into a template or beside a sentence by hand any more', () => {
    // `${error}` and `${errorMessage(...)}` in a template, and "sentence. {x.error}" in markup.
    expect(naming(/\$\{[^}]*\b(error|errorMessage\([^}]*\))\s*\}/)).toEqual([]);
    expect(naming(/[a-z]\.\s\{[^{}]*\berror\b[^{}]*\}/)).toEqual([]);
    expect(naming(/\{error \? ` \$\{/)).toEqual([]);
  });

  it('has one rule for where a sentence ends', () => {
    expect(naming(/export function asSentence/)).toEqual(['./sentence.ts']);
    expect(naming(/\/\[\.!\?[^/]*\]\$\//)).toEqual([]);
  });
});
