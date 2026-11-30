// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { describe, expect, it } from 'vitest';
import { ApiRequestError, isRouteNotServed } from '../../api/client';
import cardSrc from './PromotionCheckCard.tsx?raw';
import {
  DEFAULT_PROMOTION_DAYS,
  NO_POLICY_LABEL,
  OPERATION_NOTE,
  PROMOTION_SCOPE_NOTE,
  PROMOTION_WINDOWS,
  TOTALS_NOTE,
  UNKNOWN_VERDICT,
  countText,
  isPositive,
  offersPromotionCheck,
  operationText,
  shortHash,
  showsCounts,
  showsNoPolicy,
  showsOperation,
  sourcesText,
  toolCounts,
  totalRows,
  verdictView,
} from './promotionView';

describe('verdictView', () => {
  it('words the five verdicts', () => {
    expect(verdictView('clean').heading).toBe('No call would have been denied');
    expect(verdictView('would_deny').heading).toBe('Some calls would have been denied');
    expect(verdictView('no_traffic').heading).toBe('No tool call was decided in this window');
    expect(verdictView('not_applicable').heading).toBe('Not applicable');
    expect(verdictView('not_readable').heading).toBe('The decisions could not be read');
  });

  it('never says that promotion is safe: a clean window covers only the calls that were made', () => {
    expect(verdictView('clean').body).toContain('covers only the calls that were made');
    for (const verdict of ['clean', 'would_deny', 'no_traffic', 'not_applicable', 'not_readable']) {
      expect(`${verdictView(verdict).heading} ${verdictView(verdict).body}`).not.toMatch(/\bsafe\b/i);
    }
  });

  it('says that a person has to decide when calls would be denied, because the counts name no caller', () => {
    expect(verdictView('would_deny').body).toContain('The counts name no caller');
    expect(verdictView('would_deny').body).toContain('A person has to decide.');
  });

  it('does not word an empty window or an unreadable one as clean', () => {
    expect(verdictView('no_traffic').body).toContain('says nothing about what enforcing would block');
    expect(verdictView('not_readable').body).toContain('the check has no result');
    expect(verdictView('not_readable').body).toContain('permission to list metrics');
    expect(verdictView('no_traffic').dot).not.toBe(verdictView('clean').dot);
    expect(verdictView('not_readable').dot).not.toBe(verdictView('clean').dot);
  });

  it('shows a verdict it does not know, or none, as not known', () => {
    for (const raw of ['passed', 'ok', '', null, undefined]) {
      expect(verdictView(raw)).toBe(UNKNOWN_VERDICT);
    }
    expect(UNKNOWN_VERDICT.heading).toBe('Result not known');
    expect(verdictView(' CLEAN ').heading).toBe('No call would have been denied');
  });
});

describe('offersPromotionCheck', () => {
  it('offers the check only while the engine logs without enforcing', () => {
    expect(offersPromotionCheck('log_only')).toBe(true);
    expect(offersPromotionCheck('LOG_ONLY')).toBe(true);
    for (const mode of ['enforce', 'none', 'unknown', '', null, undefined]) {
      expect(offersPromotionCheck(mode)).toBe(false);
    }
  });
});

describe('the windows', () => {
  it('stay within the 1 to 14 days the API accepts, and start at 7', () => {
    expect(PROMOTION_WINDOWS.map((w) => w.days)).toEqual([1, 7, 14]);
    expect(PROMOTION_WINDOWS.every((w) => w.days >= 1 && w.days <= 14)).toBe(true);
    expect(PROMOTION_WINDOWS.some((w) => w.days === DEFAULT_PROMOTION_DAYS)).toBe(true);
    expect(DEFAULT_PROMOTION_DAYS).toBe(7);
  });
});

describe('the counts', () => {
  it('shows the four totals in a fixed order, under the engine’s own names', () => {
    const rows = totalRows({ allow: 120, deny: 3, no_determining_policy: 2, mismatch_errors: 0 });
    expect(rows.map((r) => r.label)).toEqual([
      'Allow decisions',
      'Deny decisions',
      'Denied because no policy applies',
      'Requests a policy could not evaluate',
    ]);
    expect(rows.map((r) => r.value)).toEqual(['120', '3', '2', '0']);
  });

  it('marks a count that speaks against promotion, and never the allow count', () => {
    expect(totalRows({ allow: 120, deny: 3, no_determining_policy: 2, mismatch_errors: 1 }).map((r) => r.alarming)).toEqual([false, true, true, true]);
    expect(totalRows({ allow: 120, deny: 0, no_determining_policy: 0, mismatch_errors: 0 }).map((r) => r.alarming)).toEqual([false, false, false, false]);
  });

  it('shows a missing count as "Not known", never as 0', () => {
    expect(totalRows(null).map((r) => r.value)).toEqual(['Not known', 'Not known', 'Not known', 'Not known']);
    expect(totalRows({ allow: 4 }).map((r) => r.value)).toEqual(['4', 'Not known', 'Not known', 'Not known']);
    expect(totalRows({ allow: 4 }).some((r) => r.alarming)).toBe(false);
    expect(countText(0)).toBe('0');
    expect(countText(null)).toBe('Not known');
    expect(countText(undefined)).toBe('Not known');
    expect(countText(Number.NaN)).toBe('Not known');
    expect(countText('7')).toBe('Not known');
  });

  it('tells a count above zero from zero and from no count', () => {
    expect(isPositive(1)).toBe(true);
    expect(isPositive(0)).toBe(false);
    expect(isPositive(null)).toBe(false);
    expect(isPositive(undefined)).toBe(false);
  });

  it('says that the two denial counts are not to be added', () => {
    expect(TOTALS_NOTE).toContain('may be counted in both denial figures');
    expect(cardSrc).toContain('{TOTALS_NOTE}');
  });

  it('shows counts with a result that has a reading, and not with one that has none', () => {
    expect(['clean', 'would_deny', 'no_traffic'].map(showsCounts)).toEqual([true, true, true]);
    expect(['not_applicable', 'not_readable', 'mystery', '', null, undefined].map(showsCounts)).toEqual([false, false, false, false, false, false]);
  });
});

describe('the counts of one tool', () => {
  // The rows of a check whose engine holds permits only: what enforcing would block is a default denial.
  const toolA = { tool_name: 't___tool-a', operation: 'AuthorizeAction', allow: 40, deny: 0, no_determining_policy: 2, listed: true };
  const toolB = { tool_name: 't___tool-b', operation: 'AuthorizeAction', allow: 0, deny: 0, no_determining_policy: 5, listed: true };

  it('shows how many requests of a tool no policy applied to, and marks them like a denial', () => {
    expect(toolCounts(toolA)).toEqual({
      allow: { text: '40', alarming: false },
      deny: { text: '0', alarming: false },
      noPolicy: { text: '2', alarming: true },
    });
    // The tool that only had default denials is the one that stands out.
    expect(toolCounts(toolB).noPolicy).toEqual({ text: '5', alarming: true });
    expect(toolCounts(toolB).deny.alarming).toBe(false);
    // The total can be traced to its tools: the same label, and the rows add up to it.
    expect(totalRows({ allow: 40, deny: 0, no_determining_policy: 7, mismatch_errors: 0 })[2]).toEqual({ label: NO_POLICY_LABEL, value: '7', alarming: true });
    expect(NO_POLICY_LABEL).toBe('Denied because no policy applies');
  });

  it('marks a deny decision as before, and never an allow count or a zero', () => {
    expect(toolCounts({ allow: 12, deny: 3, no_determining_policy: 0 })).toEqual({
      allow: { text: '12', alarming: false },
      deny: { text: '3', alarming: true },
      noPolicy: { text: '0', alarming: false },
    });
  });

  it('shows a missing count as "Not known", never as 0 and never as a denial', () => {
    expect(toolCounts({ allow: 1, deny: 0 }).noPolicy).toEqual({ text: 'Not known', alarming: false });
    expect(toolCounts({ allow: 1, deny: 0, no_determining_policy: null }).noPolicy).toEqual({ text: 'Not known', alarming: false });
    expect(toolCounts({}).allow.text).toBe('Not known');
  });

  it('has the column when some row carries the count, and not against an API that does not send it', () => {
    expect(showsNoPolicy([toolA, toolB])).toBe(true);
    expect(showsNoPolicy([{ tool_name: 'orders___get', allow: 1, deny: 0 }, toolB])).toBe(true);
    // A count of zero is a count: the column says that no request was denied by default.
    expect(showsNoPolicy([{ tool_name: 'orders___get', allow: 1, deny: 0, no_determining_policy: 0 }])).toBe(true);
    expect(showsNoPolicy([{ tool_name: 'orders___get', allow: 1, deny: 0 }])).toBe(false);
    expect(showsNoPolicy([{ tool_name: 'orders___get', allow: 1, deny: 0, no_determining_policy: null }])).toBe(false);
    expect(showsNoPolicy([])).toBe(false);
    expect(showsNoPolicy(null)).toBe(false);
  });

  it('is rendered by the card as a column of its own, under the label of the total', () => {
    expect(cardSrc).toContain('const withNoPolicy = showsNoPolicy(tools);');
    expect(cardSrc).toContain('{withNoPolicy && <th scope="col" className={TH}>{NO_POLICY_LABEL}</th>}');
    expect(cardSrc).toContain('{withNoPolicy && <td className={`${TD} ${countCls(counts.noPolicy)}`}>{counts.noPolicy.text}</td>}');
    expect(cardSrc).toContain('<td className={`${TD} ${countCls(counts.deny)}`}>{counts.deny.text}</td>');
    expect(cardSrc).toContain("const countCls = (cell: ToolCount) => (cell.alarming ? 'text-rose-800 font-medium' : 'text-slate-700');");
    // The header cells and the cells of a row come in the same order.
    const head = cardSrc.slice(cardSrc.indexOf('<thead'), cardSrc.indexOf('</thead>'));
    const body = cardSrc.slice(cardSrc.indexOf('<tbody'), cardSrc.indexOf('</tbody>'));
    expect(head.indexOf('Deny decisions')).toBeLessThan(head.indexOf('{NO_POLICY_LABEL}'));
    expect(body.indexOf('counts.deny.text')).toBeLessThan(body.indexOf('counts.noPolicy.text'));
  });
});

describe('the operation of a row', () => {
  it('is shown as the policy engine names it', () => {
    expect(operationText('AuthorizeAction')).toBe('AuthorizeAction');
    expect(operationText(' PartiallyAuthorizeActions ')).toBe('PartiallyAuthorizeActions');
    expect(operationText(null)).toBe('Not said');
  });

  it('has a column only when some row carries one', () => {
    expect(showsOperation([{ tool_name: 'orders___get', operation: 'AuthorizeAction', allow: 1, deny: 0 }])).toBe(true);
    expect(showsOperation([{ tool_name: 'orders___get', allow: 1, deny: 0 }])).toBe(false);
    expect(showsOperation([])).toBe(false);
    expect(showsOperation(null)).toBe(false);
  });

  it('explains the two operation names next to the table', () => {
    expect(OPERATION_NOTE).toContain('AuthorizeAction decides one action');
    expect(OPERATION_NOTE).toContain('PartiallyAuthorizeActions decides several tools in one request');
    expect(cardSrc).toContain('{withOperation && <p className="text-xs text-slate-600">{OPERATION_NOTE}</p>}');
  });
});

describe('sourcesText', () => {
  it('says where the counts came from', () => {
    expect(sourcesText({ metrics: 'ok', spans: 'none' })).toBe('Decision metrics: read. Per-decision detail from traces: not available.');
    expect(sourcesText({ metrics: 'not_readable', spans: 'not_readable' })).toBe(
      'Decision metrics: not readable. Per-decision detail from traces: not readable.',
    );
  });

  it('says "not known" for a source it was not told about', () => {
    expect(sourcesText(null)).toBe('Decision metrics: not known. Per-decision detail from traces: not known.');
    expect(sourcesText({ metrics: 'partial' })).toBe('Decision metrics: not known. Per-decision detail from traces: not known.');
  });
});

describe('shortHash', () => {
  it('gives the first twelve characters of a hash, and nothing for a value that is not one', () => {
    expect(shortHash('0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef')).toBe('0123456789ab');
    expect(shortHash('not-a-hash')).toBeNull();
    expect(shortHash('')).toBeNull();
    expect(shortHash(null)).toBeNull();
  });
});

describe('the card', () => {
  it('shows nothing at all against an API that does not serve the check, and an error with Retry otherwise', () => {
    expect(cardSrc).toContain('if (isRouteNotServed(cause)) return null;');
    // The 404 is decided before anything is drawn.
    expect(cardSrc.indexOf('if (isRouteNotServed(cause)) return null;')).toBeLessThan(cardSrc.indexOf('<section'));
    expect(cardSrc).toContain('<ErrorCard title="Couldn’t run the promotion check" message={error ?? \'No data was returned.\'} onRetry={reload} />');
  });

  it('does not hide the card for a 404 that names the gateway: that is a failure, shown with the API’s sentence', () => {
    // Which 404 is which is decided in one place, and tested there (`isRouteNotServed`).
    expect(cardSrc).not.toMatch(/\bisNotFound\b/);
    expect(cardSrc.match(/isRouteNotServed\(/g)).toHaveLength(1);
    // What the API answers for a gateway that left the inventory while its page was open.
    const gone = new ApiRequestError('MCP server not found', 404, 'MCP server not found');
    expect(isRouteNotServed(gone)).toBe(false);
    expect(gone.message).toBe('MCP server not found');
    // The twins: an API without the route, and a gateway or a proxy in front of it, are hidden.
    expect(isRouteNotServed(new ApiRequestError('Not Found', 404, 'Not Found'))).toBe(true);
    expect(isRouteNotServed(new ApiRequestError('Request failed with status code 404', 404, undefined, { message: 'Not Found' }))).toBe(true);
    // And no other failure is: a refusal and an outage are shown.
    for (const status of [400, 403, 500, 503]) expect(isRouteNotServed(new ApiRequestError('Not Found', status, 'Not Found'))).toBe(false);
  });

  it('only reads: one request, and its one control chooses the window', () => {
    expect([...cardSrc.matchAll(/(\w+Api)\.(\w+)\(/g)].map((m) => `${m[1]}.${m[2]}`)).toEqual(['mcpServersApi.promotionCheck']);
    expect(cardSrc.match(/<(input|select|textarea|form|button)\b/g)).toEqual(['<select']);
    expect(cardSrc).toContain('<label htmlFor={selectId} className="sr-only">Window of the promotion check</label>');
  });

  it('says that the check changes nothing', () => {
    expect(PROMOTION_SCOPE_NOTE).toContain('It changes nothing');
    expect(cardSrc).toContain('{PROMOTION_SCOPE_NOTE}');
  });

  it('marks a tool the gateway does not list, and names the tools with no decision', () => {
    expect(cardSrc).toContain('{tool.listed === false && <span className="block text-xs text-amber-900">Not a tool this gateway lists</span>}');
    expect(cardSrc).toContain('The check says nothing about these tools.');
  });
});
