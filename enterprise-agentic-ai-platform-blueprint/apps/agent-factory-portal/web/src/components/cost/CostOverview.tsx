// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { useState, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { costApi, isRouteNotServed } from '../../api/client';
import type { CostSummary } from '../../api/client';
import { DataNotes } from '../governance/agent-tabs/ObsEmptyCard';
import { agentPath } from '../shared/pagePaths';
import { Badge, CARD, EmptyCard, ErrorCard, Loading, Page, PageHeader, TABLE_HEAD, TD, TH, TabBar, formatDate } from '../shared/ui';
import { useAsync } from '../shared/useAsync';
import {
  COST_SOURCE_NOTE,
  DIMENSIONS,
  RESOURCE_TAGS_NOTE,
  accountRows,
  budgetRows,
  collectionLine,
  costTiles,
  countedLine,
  dimensionView,
  lagNote,
  roleRefusal,
  summaryNotes,
  summaryNotice,
  summaryWarning,
  tagCoverageView,
  tagRows,
  withoutCostReaderLine,
  type CostNotice,
  type Dimension,
  type TagCoverageView,
} from './costView';

const SUBTITLE =
  'What AWS billed the accounts whose cells granted the portal a cost reader role, by agent, tenant, application and cost centre, with the budgets of the cells.';

const H2 = 'text-base font-semibold text-slate-900';
const AMOUNT = 'text-right tabular-nums whitespace-nowrap';
const when = (iso: string) => formatDate(iso);

const RETRY_BTN = 'mt-3 px-3 py-1.5 rounded-lg bg-white border border-slate-300 text-slate-700 text-xs font-medium hover:bg-slate-50 transition-colors';

/**
 * A state of the page that has no figure to show: said once, in words, in place of the figures.
 * Retry is offered only under a notice that says asking again can give another answer.
 */
function NoticeCard({ notice, onRetry }: { notice: CostNotice; onRetry?: () => void }) {
  return (
    <div className={`${CARD} p-6`}>
      <h2 className="text-sm font-semibold text-slate-900">{notice.title}</h2>
      {notice.lines.map((line) => (
        <p key={line} className="text-sm text-slate-700 mt-2 max-w-3xl">{line}</p>
      ))}
      {notice.retry === true && onRetry && (
        <button type="button" onClick={onRetry} className={RETRY_BTN}>
          Retry
        </button>
      )}
    </div>
  );
}

/**
 * A table that can scroll sideways on a narrow screen, and can then be reached with the keyboard.
 * The scrolling region is named apart from the section it stands in, which carries the heading's name.
 */
function ScrollTable({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className={`${CARD} overflow-x-auto`} tabIndex={0} role="region" aria-label={`${label}, table`}>
      <table className="w-full text-sm">
        <caption className="sr-only">{label}</caption>
        {children}
      </table>
    </div>
  );
}

function TagCoverage({ view }: { view: TagCoverageView }) {
  return (
    <section aria-labelledby="cost-resource-tags">
      <h2 id="cost-resource-tags" className={H2}>Tags on the Runtimes</h2>
      <p className="text-sm text-slate-600 mt-0.5 mb-3 max-w-3xl">
        {view.summary} {RESOURCE_TAGS_NOTE}
      </p>
      {view.rows.length > 0 && (
        <ScrollTable label="Tags on the Runtimes">
          <thead className={TABLE_HEAD}>
            <tr>
              <th scope="col" className={TH}>Tag</th>
              <th scope="col" className={`${TH} text-right`}>Runtimes that carry it</th>
              <th scope="col" className={`${TH} text-right`}>Runtimes that do not</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {view.rows.map((row) => (
              <tr key={row.key}>
                <td className={`${TD} font-mono text-xs text-slate-800`}>{row.key}</td>
                <td className={`${TD} ${AMOUNT} text-slate-700`}>{row.tagged}</td>
                <td className={`${TD} ${AMOUNT} text-slate-700`}>{row.untagged}</td>
              </tr>
            ))}
          </tbody>
        </ScrollTable>
      )}
    </section>
  );
}

/** One split of the cost. A split whose tag is not active says so in place of a table. */
function Split({ summary, id }: { summary: CostSummary; id: Dimension['id'] }) {
  const view = dimensionView(summary, id);
  const byAgent = view.id === 'agent';
  return (
    <div>
      <p className="text-sm text-slate-600 mb-3 max-w-3xl">
        Grouped by the tag <span className="font-mono text-xs text-slate-800">{view.tagKey}</span>.
        {view.split && <> {view.split}</>}
        {view.note && <> {view.note}</>}
      </p>
      {!view.available ? (
        <p className={`${CARD} p-4 text-sm text-slate-700`}>
          <span className="font-medium text-slate-900">Not available.</span> {view.reason}
        </p>
      ) : view.empty ? (
        <p className={`${CARD} p-4 text-sm text-slate-700`}>{view.empty}</p>
      ) : (
        <ScrollTable label={`Cost ${view.label.toLowerCase()}`}>
          <thead className={TABLE_HEAD}>
            <tr>
              <th scope="col" className={TH}>{view.tagKey}</th>
              {byAgent && <th scope="col" className={TH}>Tenant tag</th>}
              {byAgent && <th scope="col" className={TH}>Account</th>}
              <th scope="col" className={`${TH} text-right`}>Month to date</th>
              <th scope="col" className={`${TH} text-right`}>Previous month</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {view.rows.map((row) => (
              <tr key={row.key}>
                <td className={`${TD} text-slate-800 break-words`}>
                  {row.agentRef ? (
                    <Link to={`${agentPath(row.agentRef)}?tab=cost`} className="text-blue-700 hover:underline">{row.value}</Link>
                  ) : (
                    row.value
                  )}
                </td>
                {byAgent && <td className={`${TD} text-slate-600`}>{row.tenant}</td>}
                {byAgent && <td className={`${TD} text-slate-600`}>{row.account}</td>}
                <td className={`${TD} ${AMOUNT} text-slate-800`}>{row.monthToDate}</td>
                <td className={`${TD} ${AMOUNT} text-slate-600`}>{row.previousMonth}</td>
              </tr>
            ))}
          </tbody>
        </ScrollTable>
      )}
    </div>
  );
}

/**
 * The page below its heading, for one answer of the API. Exported so that a test can draw every
 * state of it. `onRetry` asks the API again; it is offered where the answer says that helps.
 */
export function CostSummaryView({ summary, onRetry }: { summary: CostSummary; onRetry?: () => void }) {
  const [dimension, setDimension] = useState<Dimension['id']>('agent');
  const notice = summaryNotice(summary);
  const coverage = tagCoverageView(summary.resource_tag_coverage);
  // The API's notes, without the one that repeats what the notice or the warning already says.
  const notes = summaryNotes(summary);
  const without = withoutCostReaderLine(summary.accounts_without_cost_reader);

  // Cost is not collected here, not yet, or could not be read: the page says so instead of drawing empty figures.
  if (notice) {
    return (
      <div className="space-y-6">
        <NoticeCard notice={notice} onRetry={onRetry} />
        <DataNotes notes={notes} />
        {without && <p className="text-sm text-slate-600 max-w-3xl">{without}</p>}
        {/* Read from the Runtimes, so it is there also where no cost is collected. */}
        {coverage && <TagCoverage view={coverage} />}
      </div>
    );
  }

  const warning = summaryWarning(summary, when);
  const tiles = costTiles(summary);
  const tags = tagRows(summary.tags);
  const accounts = accountRows(summary, when);
  const budgets = budgetRows(summary);

  return (
    <div className="space-y-8">
      <div className="space-y-3">
        {warning && (
          <p className="text-sm text-amber-900 bg-amber-50 border border-amber-200 rounded-lg px-3 py-2" role="status">{warning}</p>
        )}
        <p className="text-sm text-slate-600 max-w-3xl">
          {collectionLine(summary, when)} {lagNote(summary)}
        </p>
        <p className="text-sm text-slate-600 max-w-3xl">
          {countedLine(summary)} {COST_SOURCE_NOTE}
        </p>
        <DataNotes notes={notes} />
      </div>

      <ul className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-3" aria-label="Cost of the month">
        {tiles.map((tile) => (
          <li key={tile.key} className={`${CARD} p-4`}>
            <p className="text-xs uppercase tracking-wide text-slate-600 font-medium">{tile.heading}</p>
            {/* A figure that does not exist is said in words, in the size of words: never as an amount. */}
            <p className={tile.available ? 'text-2xl font-semibold text-slate-900 mt-1 tabular-nums' : 'text-base font-semibold text-slate-700 mt-1 py-1'}>{tile.figure}</p>
            {tile.lines.map((line) => (
              <p key={line} className="text-xs text-slate-600 mt-1">{line}</p>
            ))}
          </li>
        ))}
      </ul>

      <section aria-labelledby="cost-tags">
        <h2 id="cost-tags" className={H2}>Cost allocation tags</h2>
        <p className="text-sm text-slate-600 mt-0.5 mb-3 max-w-3xl">
          AWS Cost Explorer attributes cost by a tag only once the payer account has activated the tag’s key. A tag that is not active gives no figure, which is not the same as no cost.
        </p>
        {tags.length === 0 ? (
          <p className={`${CARD} p-4 text-sm text-slate-700`}>The API listed no tag, so the status of the tags is not known.</p>
        ) : (
          <ScrollTable label="Cost allocation tags">
            <thead className={TABLE_HEAD}>
              <tr>
                <th scope="col" className={TH}>Tag</th>
                <th scope="col" className={TH}>Status</th>
                <th scope="col" className={TH}>How it is known</th>
                <th scope="col" className={TH}>What to do</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {tags.map((tag) => (
                <tr key={tag.key} className="align-top">
                  <td className={`${TD} font-mono text-xs text-slate-800`}>{tag.key}</td>
                  <td className={TD}><Badge cls={`${tag.badge.cls} whitespace-nowrap`} label={tag.badge.label} /></td>
                  <td className={`${TD} text-slate-600`}>{tag.source}</td>
                  <td className={`${TD} text-slate-600 min-w-[16rem]`}>
                    {tag.toDo ?? 'Nothing: the tag is active.'}
                    {tag.notes.map((note) => (
                      <span key={note} className="block text-xs mt-1">{note}</span>
                    ))}
                  </td>
                </tr>
              ))}
            </tbody>
          </ScrollTable>
        )}
      </section>

      <section aria-labelledby="cost-accounts">
        <h2 id="cost-accounts" className={H2}>Accounts</h2>
        <p className="text-sm text-slate-600 mt-0.5 mb-3 max-w-3xl">
          The whole cost of each account that was read. An account that also hosts other workloads shows their cost too.
        </p>
        {accounts.length === 0 ? (
          <p className={`${CARD} p-4 text-sm text-slate-700`}>No account was read at the last collection.</p>
        ) : (
          <ScrollTable label="Accounts">
            <thead className={TABLE_HEAD}>
              <tr>
                <th scope="col" className={TH}>Account</th>
                <th scope="col" className={TH}>Cells</th>
                <th scope="col" className={TH}>State</th>
                <th scope="col" className={`${TH} text-right`}>Month to date</th>
                <th scope="col" className={`${TH} text-right`}>Previous month</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {accounts.map((account) => (
                <tr key={account.key} className="align-top">
                  <td className={`${TD} text-slate-800 break-words`}>{account.account}</td>
                  <td className={`${TD} text-slate-600 break-words`}>{account.cells}</td>
                  <td className={`${TD} min-w-[14rem]`}>
                    <Badge cls={`${account.badge.cls} whitespace-nowrap`} label={account.badge.label} />
                    {account.detail && <span className="block text-xs text-slate-600 mt-1">{account.detail}</span>}
                    {account.readAt && <span className="block text-xs text-slate-600 mt-1">{account.readAt}</span>}
                  </td>
                  <td className={`${TD} ${AMOUNT} text-slate-800`}>{account.monthToDate}</td>
                  <td className={`${TD} ${AMOUNT} text-slate-600`}>{account.previousMonth}</td>
                </tr>
              ))}
            </tbody>
          </ScrollTable>
        )}
        {without && <p className="text-sm text-slate-600 mt-3 max-w-3xl">{without}</p>}
      </section>

      <section aria-labelledby="cost-split">
        <h2 id="cost-split" className={`${H2} mb-3`}>Cost by tag</h2>
        <TabBar
          tabs={DIMENSIONS.map((entry) => ({ id: entry.id, label: entry.label }))}
          active={dimension}
          label="Cost by tag"
          onSelect={(id) => setDimension(id as Dimension['id'])}
        />
        <Split summary={summary} id={dimension} />
      </section>

      <section aria-labelledby="cost-budgets">
        <h2 id="cost-budgets" className={H2}>Budgets</h2>
        <p className="text-sm text-slate-600 mt-0.5 mb-3 max-w-3xl">
          The AWS Budgets budget of each cell, read by its name. The portal creates and changes no budget.
        </p>
        {budgets.length === 0 ? (
          <p className={`${CARD} p-4 text-sm text-slate-700`}>The API listed no budget.</p>
        ) : (
          <ScrollTable label="Budgets">
            <thead className={TABLE_HEAD}>
              <tr>
                <th scope="col" className={TH}>Budget</th>
                <th scope="col" className={TH}>Account</th>
                <th scope="col" className={TH}>Tenant and environment</th>
                <th scope="col" className={TH}>State</th>
                <th scope="col" className={`${TH} text-right`}>Limit</th>
                <th scope="col" className={`${TH} text-right`}>Spent</th>
                <th scope="col" className={`${TH} text-right`}>Forecast</th>
                <th scope="col" className={`${TH} text-right`}>Used</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {budgets.map((budget) => (
                <tr key={budget.key} className="align-top">
                  <td className={`${TD} min-w-[16rem]`}>
                    <span className="font-mono text-xs text-slate-800 break-all">{budget.name}</span>
                    {budget.notes.map((note) => (
                      <span key={note} className="block text-xs text-slate-600 mt-1">{note}</span>
                    ))}
                  </td>
                  <td className={`${TD} text-slate-600`}>{budget.account}</td>
                  <td className={`${TD} text-slate-600`}>{budget.tenant}</td>
                  <td className={TD}><Badge cls={`${budget.badge.cls} whitespace-nowrap`} label={budget.badge.label} /></td>
                  <td className={`${TD} ${AMOUNT} text-slate-800`}>{budget.limit}</td>
                  <td className={`${TD} ${AMOUNT} text-slate-800`}>{budget.actual}</td>
                  <td className={`${TD} ${AMOUNT} text-slate-600`}>{budget.forecast}</td>
                  <td className={`${TD} ${AMOUNT} text-slate-600`}>{budget.used}</td>
                </tr>
              ))}
            </tbody>
          </ScrollTable>
        )}
      </section>

      {coverage && <TagCoverage view={coverage} />}
    </div>
  );
}

/**
 * The fleet's billed cost, for the finops and platform roles. Read-only: one request, to the
 * API's snapshot, and nothing to press but the tabs and Retry.
 */
export default function CostOverview() {
  const { data, loading, error, cause, reload } = useAsync(() => costApi.summary(), [], 'Failed to load the cost overview.');
  const refusal = roleRefusal(cause);
  return (
    <Page>
      <PageHeader title="Cost" subtitle={SUBTITLE} />
      {loading ? (
        <Loading label="Loading the cost overview…" />
      ) : isRouteNotServed(cause) ? (
        // An API that does not serve billed cost answers 404 for the route: say so, and guess nothing.
        <EmptyCard title="The cost overview is not available here" body="The API of this deployment does not serve billed cost." />
      ) : refusal ? (
        // The API's own answer to a role it does not show the fleet's cost to. Asking again changes nothing.
        <NoticeCard notice={refusal} />
      ) : error || !data ? (
        <ErrorCard title="Couldn’t load the cost overview" message={error ?? 'No data was returned.'} onRetry={reload} />
      ) : (
        <CostSummaryView summary={data} onRetry={reload} />
      )}
    </Page>
  );
}
