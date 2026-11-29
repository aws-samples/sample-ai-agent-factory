// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { describe, expect, it } from 'vitest';
import type { AgentPosture, PostureSource } from '../../../api/client';
import pageSrc from '../AgentDetail.tsx?raw';
import tabSrc from './PostureTab.tsx?raw';
import viewSrc from './postureView.ts?raw';
import {
  GUARDDUTY_WINDOW_DAYS,
  NOT_APPLICABLE_NOTE,
  NOT_ENABLED_DECISION,
  NOT_GRANTED_DECISION,
  NOT_GRANTED_GAP,
  NOT_GRANTED_NOTE,
  NOTHING_LISTED_NOTE,
  NOT_READABLE_NOTE,
  NO_CONTROL_EVALUATED_NOTE,
  POSTURE_DETAIL_NOTE,
  POSTURE_NOT_READABLE_FALLBACK,
  POSTURE_SCOPE_NOTE,
  SOURCE_ORDER,
  STATE_NOT_KNOWN,
  TRUNCATED_NOTE,
  UNKNOWN_STATE_NOTE,
  aiProtectionLine,
  artifactText,
  countCells,
  evaluatedLine,
  isPostureReason,
  itemRows,
  itemSeverity,
  matchedOnText,
  networkModeText,
  notAttributedLine,
  notReadableText,
  postureGapLine,
  resourcePolicyFact,
  sharedRoleNote,
  showsDetail,
  showsStatus,
  sourceCard,
  sourceCards,
  sourceLines,
  sourceName,
  sourceState,
  stateBadge,
  unreadableDetail,
  withheldText,
} from './postureView';

// A placeholder account id: one repeated digit, as the repository's leak guard requires.
const ACCOUNT = '1'.repeat(12);
const ROLE_ARN = `arn:aws:iam::${ACCOUNT}:role/travel-agent-runtime`;

const source = (over: Partial<PostureSource>): PostureSource => ({ source: 'guardduty', state: 'enabled', ...over });

/** The answer the design gives for an agent in an account where only GuardDuty is on. */
const POSTURE: AgentPosture = {
  agent_id: 'a1',
  assessed_at: '2026-11-29T10:00:00Z',
  readable: true,
  detail: null,
  details_shown: true,
  runtime: { role_arn: ROLE_ARN, role_shared_with: 0, artifact: 'code', container_image: null, network_mode: 'PUBLIC', resource_policy_public: false },
  sources: [
    { source: 'config', state: 'not_enabled', detail: 'AWS Config is not recording in this account and Region.', items: [] },
    { source: 'access_analyzer', state: 'not_enabled', detail: null, items: [] },
    { source: 'inspector', state: 'not_applicable', detail: 'The Runtime is deployed from code, not from a container image.', items: [] },
    { source: 'security_hub', state: 'not_enabled', detail: 'AWS Security Hub CSPM is not enabled in this account.', evaluated: null, counts: null, items: [] },
    {
      source: 'guardduty',
      state: 'enabled',
      detail: null,
      features: { ai_protection: 'not_enabled' },
      counts: { critical: 0, high: 1, medium: 0, low: 0 },
      truncated: false,
      account_findings_not_attributed: 4,
      items: [
        {
          id: 'f-1',
          type: 'UnauthorizedAccess:IAMUser/InstanceCredentialExfiltration.OutsideAWS',
          title: 'Credentials of the role were used from outside AWS.',
          severity: 'high',
          updated_at: '2026-11-28T09:00:00Z',
          matched_on: 'execution_role',
        },
      ],
    },
  ],
};

describe('the state of a source', () => {
  it('words the five states', () => {
    expect(stateBadge('enabled').label).toBe('Enabled');
    expect(stateBadge('not_enabled').label).toBe('Not enabled');
    expect(stateBadge('not_granted').label).toBe('Not granted by the cell');
    expect(stateBadge('not_readable').label).toBe('Not readable');
    expect(stateBadge('not_applicable').label).toBe('Not applicable');
    expect(stateBadge(' ENABLED ').label).toBe('Enabled');
  });

  it('shows a state it does not know, or none, as not known: never as enabled and never as off', () => {
    for (const raw of ['on', 'active', 'disabled', 'ok', 'true', 'constructor', '', null, undefined]) {
      expect(sourceState(raw)).toBeNull();
      expect(stateBadge(raw)).toBe(STATE_NOT_KNOWN);
    }
    expect(STATE_NOT_KNOWN.label).toBe('Not known');
  });

  it('does not colour "Enabled" as a good result: it says the service is on, not what it found', () => {
    expect(stateBadge('enabled').cls).not.toMatch(/emerald|green/);
    expect(stateBadge('not_enabled').cls).not.toMatch(/rose|red|amber/);
  });
});

describe('the name of a source', () => {
  it('names the five services', () => {
    expect(SOURCE_ORDER.map(sourceName)).toEqual(['Amazon GuardDuty', 'AWS Security Hub CSPM', 'Amazon Inspector', 'IAM Access Analyzer', 'AWS Config']);
    expect(sourceName(' GuardDuty ')).toBe('Amazon GuardDuty');
  });

  it('shows a source it does not know under its own word, and reads nothing from the prototype', () => {
    expect(sourceName('macie')).toBe('Macie');
    expect(sourceName('security_lake')).toBe('Security lake');
    expect(sourceName('constructor')).toBe('Constructor');
    expect(sourceName('')).toBe('Unnamed source');
    expect(sourceName(null)).toBe('Unnamed source');
  });
});

describe('what a source card says', () => {
  it('says what is read from a source that is on, with the window of the GuardDuty read', () => {
    expect(GUARDDUTY_WINDOW_DAYS).toBe(30);
    expect(sourceLines(source({}))[0]).toBe('Unarchived findings of the last 30 days that name the role this agent’s Runtime runs as.');
    expect(sourceLines(source({ source: 'security_hub' }))[0]).toBe('Findings of its controls on this agent’s Runtime.');
    expect(sourceLines(source({ source: 'inspector' }))[0]).toContain('container image');
    expect(sourceLines(source({ source: 'access_analyzer' }))[0]).toContain('An analyzer in another account is not read.');
    expect(sourceLines(source({ source: 'config' }))[0]).toContain('raise no risk reason');
  });

  it('states a service that is off as off, with the API’s sentence, and names who decides', () => {
    const lines = sourceLines(source({ source: 'security_hub', state: 'not_enabled', detail: 'AWS Security Hub CSPM is not enabled in this account.' }));
    expect(lines).toEqual(['AWS Security Hub CSPM is not enabled in this account.', NOT_ENABLED_DECISION]);
    expect(NOT_ENABLED_DECISION).toContain('a decision for the owner of the account');
    expect(NOT_ENABLED_DECISION).toContain('The portal enables no service');
    expect(NOT_ENABLED_DECISION).toContain('raises no risk reason');
  });

  it('has a sentence of its own for each source that is off when the API sends none', () => {
    expect(sourceLines(source({ state: 'not_enabled' }))[0]).toBe('Amazon GuardDuty is not enabled in this account and Region.');
    expect(sourceLines(source({ source: 'inspector', state: 'not_enabled' }))[0]).toBe('The container image of this agent’s Runtime is not covered by Amazon Inspector.');
    expect(sourceLines(source({ source: 'access_analyzer', state: 'not_enabled' }))[0]).toContain('No external-access analyzer was found');
    expect(sourceLines(source({ source: 'config', state: 'not_enabled' }))[0]).toBe('AWS Config is not recording in this account and Region.');
    expect(sourceLines(source({ source: 'macie', state: 'not_enabled' }))[0]).toBe('This service is not enabled in this account and Region.');
  });

  it('does not say who decides on a source that is on', () => {
    expect(sourceLines(source({ source: 'security_hub' }))).not.toContain(NOT_ENABLED_DECISION);
    expect(sourceLines(source({ source: 'config' }))).not.toContain(NOT_ENABLED_DECISION);
  });

  it('says that the cell has not granted the reads, and that granting is the cell owner’s decision', () => {
    expect(sourceLines(source({ state: 'not_granted' }))).toEqual([NOT_GRANTED_NOTE, NOT_GRANTED_DECISION]);
    expect(sourceLines(source({ state: 'not_granted', detail: 'The agent’s cell has not granted the posture reads.' }))).toEqual([
      'The agent’s cell has not granted the posture reads.',
      NOT_GRANTED_DECISION,
    ]);
  });

  it('labels an error code as one, and shows a sentence as sent, for a source that could not be read', () => {
    expect(sourceLines(source({ state: 'not_readable', detail: 'AccessDeniedException' }))).toEqual([NOT_READABLE_NOTE, 'Error code: AccessDeniedException.']);
    expect(sourceLines(source({ source: 'inspector', state: 'not_readable', detail: 'The image is in a registry the portal has no reader in.' }))).toEqual([
      NOT_READABLE_NOTE,
      'The image is in a registry the portal has no reader in.',
    ]);
    expect(sourceLines(source({ state: 'not_readable' }))).toEqual([NOT_READABLE_NOTE]);
    expect(unreadableDetail('  ')).toBeNull();
    expect(NOT_READABLE_NOTE).toContain('nothing is said about this agent');
  });

  it('says why a source does not apply', () => {
    expect(sourceLines(source({ source: 'inspector', state: 'not_applicable', detail: 'The Runtime is deployed from code, not from a container image.' }))).toEqual([
      'The Runtime is deployed from code, not from a container image.',
    ]);
    expect(sourceLines(source({ source: 'inspector', state: 'not_applicable' }))).toEqual([NOT_APPLICABLE_NOTE]);
  });

  it('says nothing about a source whose state it does not know', () => {
    expect(sourceLines(source({ state: 'degraded' }))).toEqual([UNKNOWN_STATE_NOTE]);
    expect(sourceLines(source({ state: 'degraded', detail: 'Partly read.' }))).toEqual([UNKNOWN_STATE_NOTE, 'Partly read.']);
    expect(sourceLines({ source: 'guardduty' } as PostureSource)).toEqual([UNKNOWN_STATE_NOTE]);
  });

  it('masks an account id in a sentence the API sends', () => {
    const lines = sourceLines(source({ source: 'access_analyzer', state: 'not_readable', detail: `The analyzer of account ${ACCOUNT} could not be listed.` }));
    expect(lines[1]).toBe('The analyzer of account ••••1111 could not be listed.');
    expect(lines.join(' ')).not.toContain(ACCOUNT);
  });

  it('never has an empty card', () => {
    for (const state of ['enabled', 'not_enabled', 'not_granted', 'not_readable', 'not_applicable', 'mystery', '']) {
      for (const name of [...SOURCE_ORDER, 'macie', '']) {
        expect(sourceLines({ source: name, state }).length).toBeGreaterThan(0);
      }
    }
  });
});

describe('GuardDuty AI Protection', () => {
  it('says what the feature being on or off means, in the words of the user guide', () => {
    const on = aiProtectionLine(source({ features: { ai_protection: 'enabled' } }));
    const off = aiProtectionLine(source({ features: { ai_protection: 'not_enabled' } }));
    expect(on).toContain('AI Protection is enabled');
    expect(on).toContain('anomalous model invocation, cost harvesting, direct prompt injection');
    expect(off).toContain('AI Protection is not enabled');
    expect(off).toContain('raises none of its AI Protection findings');
    expect(off).toContain('a decision for the owner of the account');
    // It is not said to watch the agent's own service, which the user guide does not claim.
    expect(`${on} ${off}`).not.toMatch(/AgentCore/);
  });

  it('says that the state is not known for a word it does not know, and nothing when the API names no state', () => {
    expect(aiProtectionLine(source({ features: { ai_protection: 'trial' } }))).toBe('Whether AI Protection is enabled is not known.');
    expect(aiProtectionLine(source({ features: {} }))).toBeNull();
    expect(aiProtectionLine(source({ features: null }))).toBeNull();
    expect(aiProtectionLine(source({}))).toBeNull();
  });

  it('is a line of a GuardDuty that is on, and of nothing else', () => {
    expect(aiProtectionLine(source({ state: 'not_enabled', features: { ai_protection: 'not_enabled' } }))).toBeNull();
    expect(aiProtectionLine(source({ source: 'security_hub', features: { ai_protection: 'enabled' } }))).toBeNull();
    expect(sourceLines(source({ features: { ai_protection: 'not_enabled' } })).some((line) => line.startsWith('AI Protection is not enabled'))).toBe(true);
  });
});

describe('findings of the account that are not about this agent', () => {
  it('counts them apart and says that they are not counted here', () => {
    expect(notAttributedLine({ account_findings_not_attributed: 4 })).toBe(
      '4 other unarchived findings of this account do not name this agent’s role and are not counted here.',
    );
    expect(notAttributedLine({ account_findings_not_attributed: 1 })).toBe(
      '1 other unarchived finding of this account does not name this agent’s role and is not counted here.',
    );
  });

  it('says nothing for none, and nothing for a count the API did not send', () => {
    expect(notAttributedLine({ account_findings_not_attributed: 0 })).toBeNull();
    expect(notAttributedLine({ account_findings_not_attributed: null })).toBeNull();
    expect(notAttributedLine({})).toBeNull();
    expect(notAttributedLine({ account_findings_not_attributed: Number.NaN })).toBeNull();
  });
});

describe('the controls that evaluated the Runtime', () => {
  it('counts them, and says that nothing is known when none has', () => {
    expect(evaluatedLine({ evaluated: 3 })).toBe('3 controls have evaluated this Runtime.');
    expect(evaluatedLine({ evaluated: 1 })).toBe('1 control has evaluated this Runtime.');
    expect(evaluatedLine({ evaluated: 0 })).toBe(NO_CONTROL_EVALUATED_NOTE);
    expect(evaluatedLine({ evaluated: null })).toBeNull();
    expect(evaluatedLine({})).toBeNull();
  });

  it('does not say twice that no control has evaluated the Runtime', () => {
    const lines = sourceLines(source({ source: 'security_hub', evaluated: 0, detail: 'No control has evaluated this Runtime.' }));
    expect(lines.filter((line) => /No control has evaluated/.test(line))).toHaveLength(1);
    expect(sourceLines(source({ source: 'security_hub', evaluated: 0 }))).toContain(NO_CONTROL_EVALUATED_NOTE);
  });

  it('shows no zero counts for a Runtime no control has evaluated: nothing was counted', () => {
    expect(countCells(source({ source: 'security_hub', evaluated: 0, counts: { critical: 0, high: 0, medium: 0, low: 0 } }))).toBeNull();
    // The twin: with controls evaluated, the same counts are shown.
    expect(countCells(source({ source: 'security_hub', evaluated: 3, counts: { critical: 0, high: 0, medium: 0, low: 0 } }))?.map((c) => c.value)).toEqual([0, 0, 0, 0]);
  });
});

describe('the counts of a source', () => {
  it('lists the severities the API counted, most severe first, and marks what asks for attention', () => {
    const cells = countCells(source({ counts: { low: 2, critical: 1, medium: 3, high: 0 } }));
    expect(cells?.map((c) => [c.label, c.value, c.tone])).toEqual([
      ['Critical', 1, 'critical'],
      ['High', 0, null],
      ['Medium', 3, 'attention'],
      ['Low', 2, null],
    ]);
  });

  it('lists only what was counted: a severity that was not read is not shown as zero', () => {
    const cells = countCells(source({ source: 'inspector', counts: { critical: 0, high: 2 } }));
    expect(cells?.map((c) => c.label)).toEqual(['Critical', 'High']);
    expect(countCells(source({ counts: { informational: 5, high: 1 } }))?.map((c) => c.label)).toEqual(['High', 'Informational']);
    expect(countCells(source({ counts: { high: Number.NaN, low: -1 } as Record<string, number> }))).toBeNull();
  });

  it('counts nothing for a source that is not on, even when the API sends zeros', () => {
    for (const state of ['not_enabled', 'not_granted', 'not_readable', 'not_applicable', 'mystery']) {
      expect(countCells(source({ state, counts: { critical: 0, high: 0, medium: 0, low: 0 } }))).toBeNull();
    }
    // The twin: the same counts on a source that is on are shown.
    expect(countCells(source({ counts: { critical: 0, high: 0, medium: 0, low: 0 } }))).toHaveLength(4);
  });

  it('shows nothing for missing counts, never zeros', () => {
    expect(countCells(source({ counts: null }))).toBeNull();
    expect(countCells(source({}))).toBeNull();
    expect(countCells(source({ counts: {} }))).toBeNull();
  });
});

describe('the findings of a source', () => {
  const guardduty = POSTURE.sources!.find((s) => s.source === 'guardduty')!;

  it('lists them to a role the API says is shown detail', () => {
    const rows = itemRows(guardduty, true);
    expect(rows).toHaveLength(1);
    expect(rows[0]).toMatchObject({
      severity: 'High',
      title: 'Credentials of the role were used from outside AWS.',
      type: 'UnauthorizedAccess:IAMUser/InstanceCredentialExfiltration.OutsideAWS',
      id: 'f-1',
      matchedOn: 'The role the Runtime runs as',
      status: null,
    });
  });

  it('lists nothing to a role that is not shown detail, even if rows were sent', () => {
    expect(itemRows(guardduty, false)).toEqual([]);
    expect(showsDetail({ details_shown: true })).toBe(true);
    for (const flag of [false, undefined, null, 'true', 1]) {
      expect(showsDetail({ details_shown: flag })).toBe(false);
    }
    expect(showsDetail(null)).toBe(false);
    expect(sourceCards({ ...POSTURE, details_shown: false }).every((card) => card.items.length === 0)).toBe(true);
    // The twin: the same answer with the flag set lists the finding.
    expect(sourceCards(POSTURE).find((card) => card.name === 'Amazon GuardDuty')?.items).toHaveLength(1);
  });

  it('lists nothing for a source that is not on', () => {
    expect(itemRows({ ...guardduty, state: 'not_readable' }, true)).toEqual([]);
    expect(itemRows({ ...guardduty, state: 'not_enabled' }, true)).toEqual([]);
  });

  it('falls back from the title to the type, and does not repeat a type that is the title', () => {
    expect(itemRows(source({ items: [{ type: 'BedrockAgentCore.1', severity: 'HIGH' }] }), true)[0]).toMatchObject({
      title: 'BedrockAgentCore.1',
      type: null,
      severity: 'High',
    });
    expect(itemRows(source({ items: [{}] }), true)[0]).toMatchObject({ title: 'Untitled finding', severity: 'Not rated', matchedOn: null, id: null });
  });

  it('does not show an id that only repeats the title or the type', () => {
    const control = itemRows(source({ source: 'security_hub', items: [{ id: 'BedrockAgentCore.1', type: 'BedrockAgentCore.1', title: 'Runtimes should use VPC network mode' }] }), true)[0];
    expect(control).toMatchObject({ title: 'Runtimes should use VPC network mode', type: 'BedrockAgentCore.1', id: null });
    const rule = itemRows(source({ source: 'config', items: [{ id: 'runtime-network-rule', title: 'runtime-network-rule' }] }), true)[0];
    expect(rule).toMatchObject({ title: 'runtime-network-rule', type: null, id: null });
    // The twin: an id of its own is shown, with any account id in it masked.
    expect(itemRows(source({ items: [{ id: `arn:aws:guardduty:eu-west-1:${ACCOUNT}:detector/d1/finding/f1`, title: 'A finding' }] }), true)[0].id).toBe(
      'arn:aws:guardduty:eu-west-1:••••1111:detector/d1/finding/f1',
    );
  });

  it('says that a source that is on lists nothing, to a role that is shown the list and only when no count says it', () => {
    const analyzer = source({ source: 'access_analyzer', counts: null, items: [] });
    expect(sourceLines(analyzer, true)).toContain(NOTHING_LISTED_NOTE);
    expect(sourceCard(analyzer, true).lines).toContain(NOTHING_LISTED_NOTE);
    // A role that is not sent the list cannot tell an empty list from a withheld one.
    expect(sourceLines(analyzer, false)).not.toContain(NOTHING_LISTED_NOTE);
    expect(sourceLines(analyzer)).not.toContain(NOTHING_LISTED_NOTE);
    // Counts say it already; a list that was not sent says nothing; nor does a Runtime no control evaluated.
    expect(sourceLines(source({ counts: { high: 0 }, items: [] }), true)).not.toContain(NOTHING_LISTED_NOTE);
    expect(sourceLines(source({ source: 'access_analyzer' }), true)).not.toContain(NOTHING_LISTED_NOTE);
    expect(sourceLines(source({ source: 'security_hub', evaluated: 0, items: [] }), true)).not.toContain(NOTHING_LISTED_NOTE);
    expect(sourceLines(source({ source: 'access_analyzer', items: [{ title: 'x' }] }), true)).not.toContain(NOTHING_LISTED_NOTE);
    // And never for a source that is not on.
    for (const state of ['not_enabled', 'not_granted', 'not_readable', 'not_applicable', 'mystery']) {
      expect(sourceLines(source({ state, items: [] }), true)).not.toContain(NOTHING_LISTED_NOTE);
    }
  });

  it('shows a status column only when a finding carries one, and the status as recorded', () => {
    const withStatus = itemRows(source({ source: 'config', items: [{ title: 'runtime-network-rule', status: 'NON_COMPLIANT' }, { title: 'other-rule' }] }), true);
    expect(showsStatus(withStatus)).toBe(true);
    expect(withStatus.map((row) => row.status)).toEqual(['NON_COMPLIANT', null]);
    expect(showsStatus(itemRows(guardduty, true))).toBe(false);
    expect(tabSrc).toContain('{withStatus && <th scope="col" className={TH}>Status</th>}');
  });

  it('words the severity and what ties a finding to the agent, and shows an unknown word as recorded', () => {
    expect(['critical', 'HIGH', 'Medium', 'low'].map(itemSeverity)).toEqual(['Critical', 'High', 'Medium', 'Low']);
    expect(itemSeverity('informational')).toBe('Informational');
    expect(itemSeverity('')).toBe('Not rated');
    expect(itemSeverity(null)).toBe('Not rated');
    expect(matchedOnText('execution_role')).toBe('The role the Runtime runs as');
    expect(matchedOnText('runtime')).toBe('The Runtime');
    expect(matchedOnText('container_image')).toBe('The Runtime’s container image');
    expect(matchedOnText('resource_tag')).toBe('Resource tag');
    expect(matchedOnText(null)).toBeNull();
  });

  it('masks an account id in a finding’s title and type', () => {
    const rows = itemRows(source({ source: 'access_analyzer', items: [{ title: `The role is assumable from account ${ACCOUNT}.`, type: ROLE_ARN }] }), true);
    expect(rows[0].title).toBe('The role is assumable from account ••••1111.');
    expect(rows[0].type).toBe('arn:aws:iam::••••1111:role/travel-agent-runtime');
  });
});

describe('the cards of an answer', () => {
  it('shows the five sources in a fixed order, whatever order the API sent them in', () => {
    expect(sourceCards(POSTURE).map((card) => card.name)).toEqual([
      'Amazon GuardDuty',
      'AWS Security Hub CSPM',
      'Amazon Inspector',
      'IAM Access Analyzer',
      'AWS Config',
    ]);
    expect(sourceCards(POSTURE).map((card) => card.badge.label)).toEqual(['Enabled', 'Not enabled', 'Not applicable', 'Not enabled', 'Not enabled']);
  });

  it('puts a source it does not know after them, and gives no card to a source the API did not send', () => {
    const cards = sourceCards({ details_shown: true, sources: [{ source: 'macie', state: 'not_enabled' }, { source: 'config', state: 'enabled' }] });
    expect(cards.map((card) => card.name)).toEqual(['AWS Config', 'Macie']);
    expect(sourceCards({ sources: [] })).toEqual([]);
    expect(sourceCards({})).toEqual([]);
    expect(sourceCards(null)).toEqual([]);
  });

  it('gives each card a key of its own, also when a source is sent twice', () => {
    const cards = sourceCards({ sources: [source({}), source({})] });
    expect(new Set(cards.map((card) => card.key)).size).toBe(2);
  });

  it('puts everything a card shows together', () => {
    const card = sourceCard(POSTURE.sources!.find((s) => s.source === 'guardduty')!, true);
    expect(card.badge.label).toBe('Enabled');
    expect(card.counts?.map((c) => `${c.label} ${c.value}`)).toEqual(['Critical 0', 'High 1', 'Medium 0', 'Low 0']);
    expect(card.lines).toHaveLength(3);
    expect(card.items).toHaveLength(1);
    expect(sourceLines(source({ truncated: true }))).toContain(TRUNCATED_NOTE);
    expect(sourceLines(source({ truncated: false }))).not.toContain(TRUNCATED_NOTE);
  });
});

describe('an answer in a shape the page does not expect', () => {
  it('shows less, and never fails the tab', () => {
    const odd = { details_shown: true, sources: { guardduty: { state: 'enabled' } } } as unknown as AgentPosture;
    expect(sourceCards(odd)).toEqual([]);
    expect(sourceCards({ details_shown: true, sources: [null, 'guardduty', ['x'], 3] as unknown as PostureSource[] })).toEqual([]);
    const source = { source: 'guardduty', state: 'enabled', items: 'none', counts: [1, 2], features: 'ai_protection' } as unknown as PostureSource;
    const card = sourceCard(source, true);
    expect(card.items).toEqual([]);
    expect(card.counts).toBeNull();
    expect(card.lines).toEqual(['Unarchived findings of the last 30 days that name the role this agent’s Runtime runs as.']);
  });
});

describe('what is known of the Runtime', () => {
  it('words what it is deployed from and its network mode, and "Not known" for neither', () => {
    expect(artifactText('code')).toBe('Code');
    expect(artifactText('container')).toBe('Container image');
    expect(artifactText(null)).toBe('Not known');
    expect(artifactText('zip_archive')).toBe('Zip archive');
    expect(networkModeText('PUBLIC')).toBe('Public');
    expect(networkModeText('vpc')).toBe('VPC');
    expect(networkModeText('PRIVATE_LINK')).toBe('PRIVATE_LINK');
    expect(networkModeText(null)).toBe('Not known');
  });

  it('marks a resource policy that allows every principal, and words the opposite as no more than it is', () => {
    expect(resourcePolicyFact(true)).toEqual({ text: 'A statement allows every principal without a condition', alarming: true });
    const clear = resourcePolicyFact(false);
    expect(clear).toEqual({ text: 'No statement allows every principal without a condition', alarming: false });
    expect(clear.text).not.toMatch(/safe|private|secure|restricted/i);
  });

  it('shows a resource policy that was not read as not read, never as clear', () => {
    for (const value of [null, undefined]) {
      expect(resourcePolicyFact(value)).toEqual({ text: 'Not read', alarming: false });
    }
  });

  it('says that a finding about a shared role does not say which Runtime used it', () => {
    expect(sharedRoleNote({ role_shared_with: 1 })).toBe(
      '1 other Runtime runs as this role. A finding about the role says that its credentials were used, not which Runtime used them.',
    );
    expect(sharedRoleNote({ role_shared_with: 3 })).toMatch(/^3 other Runtimes run as this role\./);
    expect(sharedRoleNote({ role_shared_with: 0 })).toBeNull();
    expect(sharedRoleNote({ role_shared_with: null })).toBeNull();
    expect(sharedRoleNote(null)).toBeNull();
  });

  it('tells a name that is kept from the caller’s role from one that is not known', () => {
    expect(withheldText(false)).toBe('Not shown to your role');
    expect(withheldText(true)).toBe('Not known');
    expect(tabSrc).toContain('<span className="text-slate-600">{withheldText(detailsShown)}</span>');
  });
});

describe('an agent whose posture could not be read', () => {
  it('gives the API’s reason, with any account id masked', () => {
    expect(notReadableText({ readable: false, detail: 'The agent’s cell has not granted the posture reads.' })).toBe('The agent’s cell has not granted the posture reads.');
    expect(notReadableText({ readable: false, detail: `The reader in account ${ACCOUNT} could not be used.` })).toBe('The reader in account ••••1111 could not be used.');
    expect(notReadableText({ readable: false, detail: null })).toBe(POSTURE_NOT_READABLE_FALLBACK);
  });

  it('says nothing of the kind for an agent that was read', () => {
    expect(notReadableText({ readable: true, detail: null })).toBeNull();
    expect(notReadableText(POSTURE)).toBeNull();
  });
});

describe('risk reasons that come from the posture reads', () => {
  const POSTURE_CODES = [
    'THREAT_FINDING_CRITICAL',
    'THREAT_FINDING_HIGH',
    'THREAT_FINDING_MEDIUM',
    'RESOURCE_POLICY_PUBLIC',
    'ROLE_EXTERNAL_ACCESS',
    'CONTROL_FAILED_HIGH',
    'CONTROL_FAILED_MEDIUM',
    'IMAGE_VULNERABILITY_CRITICAL',
    'IMAGE_VULNERABILITY_HIGH',
  ];

  it('knows the nine codes of the design', () => {
    expect(POSTURE_CODES.every(isPostureReason)).toBe(true);
    expect(isPostureReason(' threat_finding_high ')).toBe(true);
  });

  it('does not take any other reason for one', () => {
    for (const code of ['OWNERLESS', 'DATA_RESTRICTED', 'DATA_CONFIDENTIAL', 'REGISTRATION_DEPRECATED', 'THREAT_FINDING_', 'CONTROL', 'UNMANAGED', '', null, undefined]) {
      expect(isPostureReason(code)).toBe(false);
    }
  });

  it('links such a reason to the Security posture tab, and no other reason', () => {
    expect(pageSrc).toContain('{isPostureReason(reason.code) && (');
    expect(pageSrc).toContain('<Link to="?tab=posture" className="text-xs text-blue-700 hover:underline">See Security posture</Link>');
  });
});

describe('what the risk level could not draw on', () => {
  it('names the sources that were not read, with their state, in the fixed order', () => {
    expect(
      postureGapLine({ config: 'not_enabled', guardduty: 'enabled', inspector: 'not_applicable', access_analyzer: 'not_readable', security_hub: 'not_enabled' }),
    ).toBe('This level rests only on what could be read. Not read for this agent: AWS Security Hub CSPM (not enabled), IAM Access Analyzer (not readable), AWS Config (not enabled).');
    expect(postureGapLine({ guardduty: 'not_granted', config: 'enabled' })).toBe(
      'This level rests only on what could be read. Not read for this agent: Amazon GuardDuty (not granted by the cell).',
    );
  });

  it('says in one sentence that the cell granted none of the reads, instead of naming every service', () => {
    const none = Object.fromEntries(SOURCE_ORDER.map((source) => [source, 'not_granted']));
    expect(postureGapLine(none)).toBe(NOT_GRANTED_GAP);
    expect(postureGapLine({ guardduty: 'not_granted' })).toBe(NOT_GRANTED_GAP);
    expect(NOT_GRANTED_GAP).toBe('This level draws on no security service: the agent’s cell has not granted the portal the posture reads.');
    // The twin: as soon as one service is in another state, each gap is named with its own state.
    expect(postureGapLine({ ...none, guardduty: 'not_readable' })).toContain('Amazon GuardDuty (not readable), AWS Security Hub CSPM (not granted by the cell)');
    expect(postureGapLine({ ...none, inspector: 'not_applicable' })).toContain('Not read for this agent: Amazon GuardDuty (not granted by the cell)');
  });

  it('says nothing when every source was read, and counts a source that does not apply as no gap', () => {
    expect(postureGapLine({ guardduty: 'enabled', security_hub: 'enabled', inspector: 'not_applicable', access_analyzer: 'enabled', config: 'enabled' })).toBeNull();
  });

  it('counts a state it does not know as a gap, never as read', () => {
    expect(postureGapLine({ guardduty: 'degraded' })).toContain('Amazon GuardDuty (not known)');
    expect(postureGapLine({ guardduty: null })).toContain('Amazon GuardDuty (not known)');
  });

  it('says nothing against an API that sends no states', () => {
    for (const absent of [undefined, null, {}, [], 'enabled', 3]) {
      expect(postureGapLine(absent)).toBeNull();
    }
  });

  it('is shown under the reasons of an agent that has a risk level, and not for a retired registration with nothing deployed', () => {
    expect(pageSrc).toContain('const postureGap = postureGapLine(agent.posture_sources);');
    expect(pageSrc).toContain('{!closed && agent.risk && postureGap && (');
  });
});

describe('the Security posture tab', () => {
  it('says that the view is not available against an API that does not serve it, and shows any other failure with Retry', () => {
    expect(tabSrc).toContain('if (isNotFound(cause)) {');
    expect(tabSrc).toContain('<EmptyCard title="Security posture is not available here" body="The API of this deployment does not serve this view." />');
    expect(tabSrc.indexOf('if (isNotFound(cause)) {')).toBeLessThan(tabSrc.indexOf('if (error || !data) {'));
    expect(tabSrc).toContain('<ErrorCard title="Couldn’t load the security posture" message={error ?? \'No data was returned.\'} onRetry={reload} />');
  });

  it('only reads: one request, and no control of its own', () => {
    expect([...tabSrc.matchAll(/(\w+Api)\.(\w+)\(/g)].map((m) => `${m[1]}.${m[2]}`)).toEqual(['agentsApi.posture']);
    expect(tabSrc.match(/<(a|button|input|select|textarea|form|Link)\b/g)).toBeNull();
    expect(tabSrc).not.toMatch(/href=|onClick=|window\.open|navigate\(/);
  });

  it('never offers to turn a service on: no link, no address and no instruction to do so', () => {
    expect(viewSrc).not.toMatch(/https?:\/\//);
    expect(tabSrc).not.toMatch(/https?:\/\//);
    for (const state of ['not_enabled', 'not_granted']) {
      for (const name of [...SOURCE_ORDER, 'macie']) {
        const text = sourceLines({ source: name, state }).join(' ');
        expect(text).not.toMatch(/\b(click|press|select|open the console|go to|enable it|turn it on now)\b/i);
        expect(text).toMatch(/a decision for the owner of the (account|cell)/);
      }
    }
    expect(POSTURE_SCOPE_NOTE).toContain('it enables no service and changes no finding');
  });

  it('tells a role that is not shown detail who is, and shows it only then', () => {
    expect(POSTURE_DETAIL_NOTE).toContain('shown to the security, platform and SRE roles');
    expect(tabSrc).toContain('{!detailsShown && <p className="text-sm text-slate-600 mt-2">{POSTURE_DETAIL_NOTE}</p>}');
    expect(tabSrc).toContain('const detailsShown = showsDetail(data);');
  });

  it('shows why nothing could be read, and still shows whatever the API sent', () => {
    expect(tabSrc).toContain('const unreadable = notReadableText(data);');
    expect(tabSrc).toContain('{unreadable && (');
    // Neither the Runtime facts nor the cards are held back by it.
    expect(tabSrc).toContain('{data.runtime && <RuntimeFacts runtime={data.runtime} detailsShown={detailsShown} />}');
    expect(tabSrc).toContain('{cards.map((card) => (');
  });

  it('masks the account id in the role and in the address of the image', () => {
    expect(tabSrc).toContain('<MaskedCode value={role} copyLabel="role ARN" />');
    expect(tabSrc).toContain('<MaskedCode value={image} copyLabel="container image" />');
    expect(tabSrc).not.toContain('<CodeValue');
  });
});
