// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { describe, expect, it } from 'vitest';
import type { AgentPosture, PostureSource } from '../../../api/client';
import { AGENT_POSTURE_DETAIL, AGENT_POSTURE_NO_DETAIL } from '../../../api/wireFixtures';
import maskedCodeSrc from '../../shared/MaskedCode.tsx?raw';
import pageSrc from '../AgentDetail.tsx?raw';
import tabSrc from './PostureTab.tsx?raw';
import viewSrc from './postureView.ts?raw';
import {
  GUARDDUTY_WINDOW_DAYS,
  NOT_APPLICABLE_NOTE,
  NOT_ATTRIBUTED_SCOPED_NOTE,
  NOT_ENABLED_DECISION,
  NOT_GRANTED_DECISION,
  NOT_GRANTED_GAP,
  NOT_GRANTED_NOTE,
  NOTHING_LISTED_NOTE,
  NOT_READABLE_NOTE,
  NO_CONTROL_EVALUATED_NOTE,
  NO_RULE_EVALUATED_NOTE,
  POLICY_NOT_OPEN,
  POLICY_NOT_READ,
  POLICY_OPEN,
  POLICY_OPEN_IAM_NOTE,
  POLICY_OPEN_TOKEN_NOTE,
  POLICY_OPEN_UNKNOWN_NOTE,
  POSTURE_DETAIL_NOTE,
  POSTURE_NOT_READABLE_FALLBACK,
  POSTURE_SCOPE_NOTE,
  SOURCE_ORDER,
  STATE_NOT_KNOWN,
  TRUNCATED_NOTE,
  TRUNCATED_RULES_NOTE,
  UNKNOWN_STATE_NOTE,
  aiProtectionLine,
  artifactText,
  authorizerText,
  countCells,
  evaluatedLine,
  isPostureReason,
  itemRows,
  itemSeverity,
  listWording,
  maskImageAddress,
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
// Twelve digits that are not an account id: a run inside a hexadecimal identifier. Put together
// here, because the leak guard rejects twelve different digits in a row in a source file.
const DIGIT_RUN = ['1234', '5678', '9012'].join('');
const HEX_ID = `7ab3c9d0e1f4a${DIGIT_RUN}bcd5e6f`;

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
      '4 other unarchived findings of this account and Region do not name this agent’s role and are not counted here.',
    );
    expect(notAttributedLine({ account_findings_not_attributed: 1 })).toBe(
      '1 other unarchived finding of this account and Region does not name this agent’s role and is not counted here.',
    );
  });

  it('tells a caller who reads by tenant that the number leaves out what that caller is not shown', () => {
    // The API counts among what the caller is shown: for such a caller it is not the account's total.
    const scoped = notAttributedLine({ account_findings_not_attributed: 2 }, true);
    expect(scoped).toBe(
      `2 other unarchived findings of this account and Region do not name this agent’s role and are not counted here. ${NOT_ATTRIBUTED_SCOPED_NOTE}`,
    );
    expect(NOT_ATTRIBUTED_SCOPED_NOTE).toBe('A finding about the role of an agent you are not shown is not in this number.');
    expect(sourceLines(source({ account_findings_not_attributed: 2 }), true, true)).toContain(scoped);
    // The twin: a caller who reads the fleet is sent the account's number, and is told nothing of the kind.
    expect(notAttributedLine({ account_findings_not_attributed: 2 })).not.toContain('you are not shown');
    expect(notAttributedLine({ account_findings_not_attributed: 2 }, false)).not.toContain('you are not shown');
    expect(sourceLines(source({ account_findings_not_attributed: 2 }), true).join(' ')).not.toContain('you are not shown');
    // No count, no sentence, whoever asks.
    expect(notAttributedLine({ account_findings_not_attributed: 0 }, true)).toBeNull();
    expect(notAttributedLine({}, true)).toBeNull();
  });

  it('says nothing for none, and nothing for a count the API did not send', () => {
    expect(notAttributedLine({ account_findings_not_attributed: 0 })).toBeNull();
    expect(notAttributedLine({ account_findings_not_attributed: null })).toBeNull();
    expect(notAttributedLine({})).toBeNull();
    expect(notAttributedLine({ account_findings_not_attributed: Number.NaN })).toBeNull();
  });
});

describe('the controls and the rules that evaluated the Runtime', () => {
  it('counts the controls of Security Hub CSPM, and says that nothing is known when none has', () => {
    expect(evaluatedLine({ source: 'security_hub', evaluated: 3 })).toBe('3 controls have evaluated this Runtime.');
    expect(evaluatedLine({ source: 'security_hub', evaluated: 1 })).toBe('1 control has evaluated this Runtime.');
    expect(evaluatedLine({ source: 'security_hub', evaluated: 0 })).toBe(NO_CONTROL_EVALUATED_NOTE);
    expect(evaluatedLine({ source: 'security_hub', evaluated: null })).toBeNull();
    expect(evaluatedLine({ source: 'security_hub' })).toBeNull();
  });

  it('counts rules for AWS Config, never controls: the count is of the rules that evaluated the Runtime', () => {
    expect(evaluatedLine({ source: 'config', evaluated: 2 })).toBe('2 rules have evaluated this Runtime.');
    expect(evaluatedLine({ source: 'config', evaluated: 1 })).toBe('1 rule has evaluated this Runtime.');
    expect(evaluatedLine({ source: ' Config ', evaluated: 0 })).toBe(NO_RULE_EVALUATED_NOTE);
    const lines = sourceLines(source({ source: 'config', evaluated: 2, counts: { non_compliant: 1 } }));
    expect(lines).toContain('2 rules have evaluated this Runtime.');
    expect(lines.join(' ')).not.toMatch(/control/i);
    // The twin: the same count on Security Hub CSPM is a count of controls.
    expect(sourceLines(source({ source: 'security_hub', evaluated: 2 }))).toContain('2 controls have evaluated this Runtime.');
  });

  it('says nothing of a count on a source whose count has no unit it knows', () => {
    for (const name of ['guardduty', 'inspector', 'access_analyzer', 'macie', '']) {
      expect(evaluatedLine({ source: name, evaluated: 3 })).toBeNull();
    }
  });

  it('does not say twice that no rule has evaluated the Runtime', () => {
    const lines = sourceLines(source({ source: 'config', evaluated: 0, detail: 'No AWS Config rule has evaluated this Runtime.' }));
    expect(lines.filter((line) => /has evaluated this Runtime/.test(line))).toHaveLength(1);
    expect(sourceLines(source({ source: 'config', evaluated: 0 }))).toContain(NO_RULE_EVALUATED_NOTE);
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

  it('names the one thing IAM Access Analyzer and AWS Config count, which is not a severity', () => {
    expect(countCells(source({ source: 'access_analyzer', counts: { external_access: 1 } }))).toEqual([
      { key: 'external_access', label: 'External access', value: 1, tone: null },
    ]);
    expect(countCells(source({ source: 'config', counts: { non_compliant: 1 }, evaluated: 2 }))).toEqual([
      { key: 'non_compliant', label: 'Noncompliant', value: 1, tone: null },
    ]);
  });
});

describe('what the counts and the list of a source are called', () => {
  it('calls the results of AWS Config rule results, because a compliant one is listed too', () => {
    expect(listWording('config')).toEqual({
      counts: 'Rule results for this Runtime',
      items: 'Rule results of AWS Config for this Runtime',
      column: 'Rule',
    });
    const card = sourceCard(
      source({
        source: 'config',
        evaluated: 2,
        counts: { non_compliant: 1 },
        items: [
          { id: 'network-rule', type: 'AWS Config rule', title: 'network-rule', status: 'NON_COMPLIANT', matched_on: 'runtime' },
          { id: 'a-custom-rule', type: 'AWS Config rule', title: 'a-custom-rule', status: 'COMPLIANT', matched_on: 'runtime' },
        ],
      }),
      true,
    );
    expect(card.wording.counts).toBe('Rule results for this Runtime');
    expect(card.items.map((row) => row.status)).toEqual(['NON_COMPLIANT', 'COMPLIANT']);
    // Nothing on the card calls a compliant result a finding.
    expect(`${Object.values(card.wording).join(' ')} ${card.lines.join(' ')}`).not.toMatch(/\bfindings?\b/i);
    expect(card.lines[0]).toContain('the compliant ones included');
  });

  it('calls what every other source holds findings about this agent', () => {
    for (const name of ['guardduty', 'security_hub', 'inspector', 'access_analyzer', 'macie']) {
      expect(listWording(name).counts).toBe('Findings about this agent');
      expect(listWording(name).column).toBe('Finding');
    }
    expect(listWording('guardduty').items).toBe('Findings of Amazon GuardDuty about this agent');
    expect(sourceCard(source({}), true).wording).toEqual(listWording('guardduty'));
  });

  it('is what the tab draws: the heading over the counts, the caption, the region and the column', () => {
    expect(tabSrc).toContain('<p className="text-xs font-medium text-slate-700 mt-3">{card.wording.counts}</p>');
    expect(tabSrc).toContain('role="region" aria-label={card.wording.items}>');
    expect(tabSrc).toContain('<caption className="sr-only">{card.wording.items}</caption>');
    expect(tabSrc).toContain('<th scope="col" className={TH}>{card.wording.column}</th>');
    expect(tabSrc).not.toContain('Findings about this agent');
    expect(tabSrc).not.toMatch(/Findings of \{/);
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
    // The twin: an id of its own is shown, with the account id of an ARN masked.
    expect(itemRows(source({ items: [{ id: `arn:aws:guardduty:eu-west-1:${ACCOUNT}:detector/d1/finding/f1`, title: 'A finding' }] }), true)[0].id).toBe(
      'arn:aws:guardduty:eu-west-1:••••1111:detector/d1/finding/f1',
    );
  });

  it('shows a finding’s id as it is: twelve digits inside an id are part of the id, not an account', () => {
    // An id made of hexadecimal characters, the form the review reports for GuardDuty, can hold a run of twelve digits.
    expect(HEX_ID).toMatch(/^[0-9a-f]{32}$/);
    const [row] = itemRows(source({ items: [{ id: HEX_ID, title: 'A finding' }] }), true);
    expect(row.id).toBe(HEX_ID);
    expect(row.id).not.toContain('•');
    // An id whose last group is twelve digits, as the id of an IAM Access Analyzer finding can be.
    const uuid = `8f14e45f-ceea-467f-a9d2-${DIGIT_RUN}`;
    expect(itemRows(source({ source: 'access_analyzer', items: [{ id: uuid, type: 'ExternalAccess' }] }), true)[0].id).toBe(uuid);
    // The twins: the account id of an ARN is still masked, also when the id after it holds such a run,
    // and an account id in a title is masked as before.
    const arn = `arn:aws:inspector2:eu-west-1:${ACCOUNT}:finding/${HEX_ID}`;
    expect(itemRows(source({ source: 'inspector', items: [{ id: arn, title: 'A finding' }] }), true)[0].id).toBe(
      `arn:aws:inspector2:eu-west-1:••••1111:finding/${HEX_ID}`,
    );
    expect(itemRows(source({ items: [{ id: 'f-1', title: `Used by account ${ACCOUNT}.` }] }), true)[0].title).toBe('Used by account ••••1111.');
  });

  it('does not show an id a second time when it repeats a title that holds an account id', () => {
    const name = `network-rule-${ACCOUNT}`;
    const [row] = itemRows(source({ source: 'config', items: [{ id: name, title: name, type: 'AWS Config rule' }] }), true);
    expect(row).toMatchObject({ title: 'network-rule-••••1111', id: null });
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

  it('says that more can exist than was read, and nothing about which part was read', () => {
    // The API reads the most severe first for some sources only, and does not say for which answer.
    expect(TRUNCATED_NOTE).toBe('More findings can exist than were read, so the counts and the list can be incomplete.');
    for (const name of [...SOURCE_ORDER, 'macie']) {
      const text = sourceLines(source({ source: name, truncated: true, counts: { critical: 0, high: 0, medium: 1, low: 0 } })).join(' ');
      expect(text).not.toMatch(/most severe|read first/i);
      expect(text).toMatch(/can be incomplete\./);
    }
    // AWS Config holds rule results, not findings.
    expect(sourceLines(source({ source: 'config', truncated: true }))).toContain(TRUNCATED_RULES_NOTE);
    expect(sourceLines(source({ source: 'config', truncated: true }))).not.toContain(TRUNCATED_NOTE);
    expect(TRUNCATED_RULES_NOTE).toBe('More rule results can exist than were read, so the count and the list can be incomplete.');
    // The twin: a source that read everything says nothing of the kind, and nor does one that is not on.
    expect(sourceLines(source({ source: 'security_hub', truncated: false })).join(' ')).not.toMatch(/incomplete/);
    expect(sourceLines(source({ state: 'not_readable', truncated: true })).join(' ')).not.toMatch(/incomplete/);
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

  it('marks a statement for every principal on a Runtime whose callers AWS IAM authorizes, as the API’s own rule does', () => {
    expect(resourcePolicyFact(true, 'AWS_IAM')).toEqual({ text: POLICY_OPEN, note: POLICY_OPEN_IAM_NOTE, alarming: true });
    expect(resourcePolicyFact(true, ' aws_iam ').alarming).toBe(true);
    expect(POLICY_OPEN).toBe('A statement allows every principal without a condition');
    expect(POLICY_OPEN_IAM_NOTE).toContain('AWS IAM authorizes the callers of this Runtime');
  });

  it('does not mark it on a Runtime whose callers present a token: the service requires that statement there', () => {
    const fact = resourcePolicyFact(true, 'CUSTOM_JWT');
    expect(fact).toEqual({ text: POLICY_OPEN, note: POLICY_OPEN_TOKEN_NOTE, alarming: false });
    // The fact is still stated, and the note says why it opens nothing.
    expect(fact.note).toContain('checked before this policy is evaluated');
    expect(fact.note).toContain('lets in no caller without a valid token');
    expect(fact.note).not.toMatch(/safe|secure|private/i);
  });

  it('does not mark it when who authorizes a caller was not read, and says that it is not known', () => {
    for (const authorizer of [null, undefined, '', '  ', 'NONE', 'oauth2', 'constructor']) {
      expect(resourcePolicyFact(true, authorizer)).toEqual({ text: POLICY_OPEN, note: POLICY_OPEN_UNKNOWN_NOTE, alarming: false });
    }
    expect(resourcePolicyFact(true)).toEqual({ text: POLICY_OPEN, note: POLICY_OPEN_UNKNOWN_NOTE, alarming: false });
    expect(POLICY_OPEN_UNKNOWN_NOTE).toContain('is not known');
  });

  it('words a policy without such a statement as no more than it is, whoever authorizes a caller', () => {
    for (const authorizer of ['AWS_IAM', 'CUSTOM_JWT', null, undefined]) {
      const clear = resourcePolicyFact(false, authorizer);
      expect(clear).toEqual({ text: POLICY_NOT_OPEN, note: null, alarming: false });
      expect(clear.text).not.toMatch(/safe|private|secure|restricted/i);
    }
    expect(POLICY_NOT_OPEN).toBe('No statement allows every principal without a condition');
  });

  it('shows a resource policy that was not read as not read, never as clear and never as an alarm', () => {
    for (const value of [null, undefined]) {
      for (const authorizer of ['AWS_IAM', 'CUSTOM_JWT', null]) {
        expect(resourcePolicyFact(value, authorizer)).toEqual({ text: POLICY_NOT_READ, note: null, alarming: false });
      }
    }
    expect(POLICY_NOT_READ).toBe('Not read');
  });

  it('names who authorizes a caller beside the resource policy, and "Not known" when it was not read', () => {
    expect(authorizerText('AWS_IAM')).toBe('AWS IAM (SigV4)');
    expect(authorizerText('CUSTOM_JWT')).toBe('JSON Web Token (custom authorizer)');
    expect(authorizerText(' custom_jwt ')).toBe('JSON Web Token (custom authorizer)');
    for (const unread of [null, undefined, '', '  ']) {
      expect(authorizerText(unread)).toBe('Not known');
    }
    // A word this build does not know is shown as recorded, never as one of the two it knows.
    expect(authorizerText('MUTUAL_TLS')).toBe('MUTUAL_TLS');
    expect(authorizerText(' Mutual_Tls ')).toBe('Mutual_Tls');
    expect(tabSrc).toContain('<Field className="lg:col-span-2" label="Caller authentication">{authorizerText(runtime.inbound_authorizer)}</Field>');
    expect(tabSrc.indexOf('label="Caller authentication"')).toBeLessThan(tabSrc.indexOf('label="Resource policy"'));
  });

  it('reads the statement and the authorizer together on the tab, and draws the note under the fact', () => {
    expect(tabSrc).toContain('const policy = resourcePolicyFact(runtime.resource_policy_public, runtime.inbound_authorizer);');
    expect(tabSrc).toContain("<span className={policy.alarming ? 'font-medium text-rose-800' : undefined}>{policy.text}</span>");
    expect(tabSrc).toContain('{policy.note && <span className="block text-xs text-slate-600 mt-1">{policy.note}</span>}');
    expect(tabSrc.match(/resourcePolicyFact\(/g)).toHaveLength(1);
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

  it('tells a caller who reads by tenant that the other Runtimes are counted among the agents that caller is shown', () => {
    expect(sharedRoleNote({ role_shared_with: 1 }, true)).toBe(
      '1 other Runtime among the agents you are shown runs as this role. A finding about the role says that its credentials were used, not which Runtime used them.',
    );
    expect(sharedRoleNote({ role_shared_with: 3 }, true)).toMatch(/^3 other Runtimes among the agents you are shown run as this role\./);
    // The twin: a caller who reads the fleet is sent the count of every Runtime, and reads it as that.
    expect(sharedRoleNote({ role_shared_with: 1 }, false)).not.toContain('you are shown');
    expect(sharedRoleNote({ role_shared_with: 0 }, true)).toBeNull();
    expect(tabSrc).toContain('const shared = sharedRoleNote(runtime, scoped);');
  });

  it('takes the scope of the caller from the profile, because the answer carries none', () => {
    expect(tabSrc).toContain('const scoped = isScoped(user);');
    expect(tabSrc).toContain('const cards = sourceCards(data, scoped);');
    expect(tabSrc).toContain("import { isScoped } from '../../shared/readScope';");
  });

  it('tells a name that is kept from the caller’s role from one that is not known', () => {
    expect(withheldText(false)).toBe('Not shown to your role');
    expect(withheldText(true)).toBe('Not known');
    expect(tabSrc).toContain('<span className="text-slate-600">{withheldText(detailsShown)}</span>');
  });
});

describe('the address of the container image', () => {
  const REGISTRY = `${ACCOUNT}.dkr.ecr.eu-west-1.amazonaws.com`;

  it('masks the account id of the registry, and one inside the repository’s name', () => {
    expect(maskImageAddress(`${REGISTRY}/returns-helper:1.4.2`)).toBe('••••1111.dkr.ecr.eu-west-1.amazonaws.com/returns-helper:1.4.2');
    expect(maskImageAddress(`${REGISTRY}/cdk-container-assets-${ACCOUNT}-eu-west-1:latest`)).toBe(
      '••••1111.dkr.ecr.eu-west-1.amazonaws.com/cdk-container-assets-••••1111-eu-west-1:latest',
    );
    expect(maskImageAddress(`${REGISTRY}/alpha`)).not.toContain(ACCOUNT);
  });

  it('shows the digest and the tag as they are: twelve digits inside one are not an account id', () => {
    const digest = `sha256:ab${DIGIT_RUN}cdef${'0a'.repeat(23)}`;
    expect(digest).toHaveLength(7 + 64);
    const shown = maskImageAddress(`${REGISTRY}/alpha@${digest}`);
    expect(shown).toBe(`••••1111.dkr.ecr.eu-west-1.amazonaws.com/alpha@${digest}`);
    expect(shown.slice(shown.indexOf('@'))).not.toContain('•');
    // A tag of twelve digits (a build time), and a tag together with a digest.
    expect(maskImageAddress(`${REGISTRY}/alpha:${DIGIT_RUN}`)).toBe(`••••1111.dkr.ecr.eu-west-1.amazonaws.com/alpha:${DIGIT_RUN}`);
    expect(maskImageAddress(`${REGISTRY}/alpha:v7@${digest}`)).toBe(`••••1111.dkr.ecr.eu-west-1.amazonaws.com/alpha:v7@${digest}`);
  });

  it('takes a colon before the last slash for the port of a registry, not for a tag', () => {
    expect(maskImageAddress(`registry.example.com:5000/team-${ACCOUNT}/alpha:v1`)).toBe('registry.example.com:5000/team-••••1111/alpha:v1');
    expect(maskImageAddress('alpha:v1')).toBe('alpha:v1');
    expect(maskImageAddress('')).toBe('');
  });

  it('is what the tab shows the image through, and the copy button still copies the full address', () => {
    expect(tabSrc).toContain('<MaskedCode value={image} copyLabel="container image" mask={maskImageAddress} />');
    expect(maskedCodeSrc).toContain('<code className="text-xs font-mono text-slate-700 break-all">{mask(value)}</code>');
    expect(maskedCodeSrc).toContain('<CopyButton value={value} label={copyLabel} />');
    // Without a rule of its own a value is masked as before: every account id in it.
    expect(maskedCodeSrc).toContain('mask = maskAccountIds');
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
    expect(tabSrc).toContain('if (isRouteNotServed(cause)) {');
    expect(tabSrc).toContain('<EmptyCard title="Security posture is not available here" body="The API of this deployment does not serve this view." />');
    expect(tabSrc.indexOf('if (isRouteNotServed(cause)) {')).toBeLessThan(tabSrc.indexOf('if (error || !data) {'));
    expect(tabSrc).toContain('<ErrorCard title="Couldn’t load the security posture" message={error ?? \'No data was returned.\'} onRetry={reload} />');
  });

  it('does not take a 404 that names the agent for an API that does not serve the view', () => {
    // "Agent not found" is the API's own sentence about the agent: it is shown, with Retry.
    // Which 404 is which is decided in one place, and tested there (`isRouteNotServed`).
    expect(tabSrc).not.toMatch(/\bisNotFound\b/);
    expect(tabSrc.match(/isRouteNotServed\(/g)).toHaveLength(1);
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
    expect(tabSrc).toContain('{data.runtime && <RuntimeFacts runtime={data.runtime} detailsShown={detailsShown} scoped={scoped} />}');
    expect(tabSrc).toContain('{cards.map((card) => (');
  });

  it('masks the account id in the role and in the address of the image', () => {
    expect(tabSrc).toContain('<MaskedCode value={role} copyLabel="role ARN" />');
    expect(tabSrc).toContain('<MaskedCode value={image} copyLabel="container image" mask={maskImageAddress} />');
    expect(tabSrc).not.toContain('<CodeValue');
  });
});

describe('the answer the API itself gives (its wire fixtures)', () => {
  const cards = sourceCards(AGENT_POSTURE_DETAIL);
  const card = (name: string) => cards.find((c) => c.name === name)!;

  it('draws one card per source, each enabled, in the fixed order', () => {
    expect(cards.map((c) => [c.name, c.badge.label])).toEqual([
      ['Amazon GuardDuty', 'Enabled'],
      ['AWS Security Hub CSPM', 'Enabled'],
      ['Amazon Inspector', 'Enabled'],
      ['IAM Access Analyzer', 'Enabled'],
      ['AWS Config', 'Enabled'],
    ]);
  });

  it('does not mark the statement for every principal of a Runtime whose callers present a token', () => {
    const runtime = AGENT_POSTURE_DETAIL.runtime!;
    expect([runtime.resource_policy_public, runtime.inbound_authorizer]).toEqual([true, 'CUSTOM_JWT']);
    expect(resourcePolicyFact(runtime.resource_policy_public, runtime.inbound_authorizer)).toEqual({
      text: POLICY_OPEN,
      note: POLICY_OPEN_TOKEN_NOTE,
      alarming: false,
    });
    expect(authorizerText(runtime.inbound_authorizer)).toBe('JSON Web Token (custom authorizer)');
    // The twin: the same statement on a Runtime whose callers AWS IAM authorizes is marked.
    expect(resourcePolicyFact(runtime.resource_policy_public, 'AWS_IAM').alarming).toBe(true);
  });

  it('shows the sentence the API sends for a source that is on: one Region’s detector, the analyzer’s zone of trust', () => {
    expect(card('Amazon GuardDuty').lines[1]).toBe(
      'The detector of the Runtime\'s Region was read. A finding that Amazon GuardDuty raised in another Region is not listed here.',
    );
    expect(card('IAM Access Analyzer').lines[1]).toBe('The analyzer that was read trusts this account alone.');
  });

  it('counts by severity for three sources, and under one word of its own for the other two', () => {
    expect(card('Amazon GuardDuty').counts?.map((c) => `${c.label} ${c.value}`)).toEqual(['Critical 1', 'High 1', 'Medium 0', 'Low 0']);
    expect(card('Amazon Inspector').counts?.map((c) => `${c.label} ${c.value}`)).toEqual(['Critical 0', 'High 1']);
    expect(card('IAM Access Analyzer').counts?.map((c) => `${c.label} ${c.value}`)).toEqual(['External access 1']);
    expect(card('AWS Config').counts?.map((c) => `${c.label} ${c.value}`)).toEqual(['Noncompliant 1']);
  });

  it('words the results of AWS Config as rule results, the compliant one included, and counts rules', () => {
    const config = card('AWS Config');
    expect(config.lines).toContain('2 rules have evaluated this Runtime.');
    expect(config.wording.counts).toBe('Rule results for this Runtime');
    expect(config.items.map((row) => [row.title, row.type, row.id, row.status])).toEqual([
      ['runtime-private-network-required', 'AWS Config rule', null, 'NON_COMPLIANT'],
      ['a-custom-rule', 'AWS Config rule', null, 'COMPLIANT'],
    ]);
    expect(card('AWS Security Hub CSPM').lines).toContain('1 control has evaluated this Runtime.');
  });

  it('lists a finding with no title under its type, and masks only the account id of an ARN in an id', () => {
    expect(card('IAM Access Analyzer').items[0]).toMatchObject({ title: 'ExternalAccess', type: null, id: 'access-alpha', severity: 'Not rated', status: 'ACTIVE' });
    expect(card('AWS Security Hub CSPM').items[0].id).toBe(
      'arn:aws:securityhub:eu-west-1:••••2222:security-control/BedrockAgentCore.1/finding/bedrockagentcore.1-79',
    );
    expect(card('Amazon GuardDuty').items.map((row) => row.id)).toEqual(['sequence-about-alpha', 'finding-about-alpha']);
  });

  it('masks the account id of the image’s registry', () => {
    expect(maskImageAddress(AGENT_POSTURE_DETAIL.runtime!.container_image!)).toBe('••••2222.dkr.ecr.eu-west-1.amazonaws.com/alpha:v7');
  });

  it('lists nothing to a role the API says is not shown detail, and still shows the states and the counts', () => {
    const plain = sourceCards(AGENT_POSTURE_NO_DETAIL, true);
    expect(showsDetail(AGENT_POSTURE_NO_DETAIL)).toBe(false);
    expect(plain.every((c) => c.items.length === 0)).toBe(true);
    expect(plain.map((c) => c.counts)).toEqual(cards.map((c) => c.counts));
    expect(AGENT_POSTURE_NO_DETAIL.runtime).toMatchObject({ role_arn: null, container_image: null, artifact: 'container', inbound_authorizer: 'CUSTOM_JWT' });
    // That caller reads by tenant: whenever the API sends it the count of the other findings,
    // the line beside GuardDuty says what the count leaves out. A caller who reads the fleet is never told so.
    const others = AGENT_POSTURE_NO_DETAIL.sources?.[0].account_findings_not_attributed;
    const counted = typeof others === 'number' && others > 0;
    expect(plain[0].lines.some((line) => line.endsWith(NOT_ATTRIBUTED_SCOPED_NOTE))).toBe(counted);
    expect(plain[0].lines.some((line) => line.includes('other unarchived finding'))).toBe(counted);
    expect(cards[0].lines.some((line) => line.endsWith(NOT_ATTRIBUTED_SCOPED_NOTE))).toBe(false);
  });
});
