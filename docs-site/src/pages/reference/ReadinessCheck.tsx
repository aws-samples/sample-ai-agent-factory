import { Fragment, useEffect, useMemo, useRef, useState, type FormEvent } from 'react';
import { Link } from 'react-router-dom';
import { Button } from '../../components/Button';
import { SITE_NAME } from '../../components/metaCollector';
import { SmallSource } from '../../components/Sources';
import { getProjectById } from '../../content/data';
import { githubUrl } from '../../content/facts';
import {
  nextStatements,
  readinessGroups,
  readinessLead,
  readinessNoScriptNote,
  readinessNote,
  readinessScore,
  readinessSummary,
  readinessTitle,
  type ResolvedStatement,
} from '../../content/readiness';
import { PATHS, projectPath, SELF_CHECK_ID } from '../../paths';
import { clearTicked, setTicked, useTicked } from './readinessStore';
import { ScorePips } from './ScorePips';
import styles from './ReadinessCheck.module.css';

/** The section of the Security page that holds the security controls. The self-check is on the same page. */
const CONTROLS_FRAGMENT = '#controls';

/**
 * Where on this site the reader finds what stands behind a statement: a path of the site, or a
 * fragment for a part of the page the self-check is on.
 */
function behindPath(statement: ResolvedStatement): string {
  const { basis } = statement;
  switch (basis.kind) {
    case 'control':
      return `${PATHS.conceptsAgentFactory}#question-${statement.questionId}`;
    case 'capability':
      return `${PATHS.conceptsCapabilityContracts}#matrix-${basis.capabilityId}`;
    case 'security':
      return CONTROLS_FRAGMENT;
    case 'fact':
      return PATHS.costsAndCleanup;
    case 'portal-rule':
      return `${projectPath('blueprint')}#agent-factory-portal`;
  }
}

/**
 * The link to what stands behind a statement. A part of this page is a plain link inside the page:
 * the browser scrolls to it, which a link of the router to the page it is already on does not.
 */
function BehindLink({ statement }: { statement: ResolvedStatement }) {
  const path = behindPath(statement);
  const label = statement.behind.replace(/\.$/, '');
  return path.startsWith('#') ? <a href={path}>{label}</a> : <Link to={path}>{label}</Link>;
}

/**
 * True when one line of the repository stands behind the statement. Its source is then linked
 * beside it. A statement that rests on a row of a matrix or on a fact of every project links that
 * row or those facts, where each project's sources are.
 */
function hasOwnSource(statement: ResolvedStatement): boolean {
  return statement.basis.kind === 'control' || statement.basis.kind === 'portal-rule';
}

/** "Blueprint, with the optional portal", each project a link to its page. */
function ShownBy({ statement }: { statement: ResolvedStatement }) {
  return (
    <>
      {statement.projectIds.map((id, index) => (
        <Fragment key={id}>
          {index > 0 && ', '}
          <Link to={projectPath(id)}>{getProjectById(id)?.shortName ?? id}</Link>
        </Fragment>
      ))}
      {statement.condition && `, ${statement.condition}`}
    </>
  );
}

type CopyState = 'idle' | 'copied' | 'manual';

/**
 * The production readiness self-check: fifteen statements a team ticks for its own platform.
 *
 * The ticks are kept in memory by `readinessStore` and nowhere else, so nothing is stored and
 * nothing is sent. The form has autocomplete off, so that a browser does not bring the ticks back
 * after a reload: the page says that they are gone then.
 *
 * Counting takes script. Where a browser runs none, the boxes still tick, so the stylesheet leaves
 * the result out there (a score that stays at zero beside ticked boxes would be wrong) and a line
 * says why.
 */
export function ReadinessCheck() {
  const ticked = useTicked();
  const groups = useMemo(() => readinessGroups(), []);
  const score = readinessScore(ticked, groups);
  const next = nextStatements(ticked, 3, groups);
  const summary = readinessSummary(ticked, SITE_NAME, groups);
  const [copyState, setCopyState] = useState<CopyState>('idle');
  const root = useRef<HTMLDivElement>(null);
  const manual = useRef<HTMLTextAreaElement>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  // A box ticked before this script ran is taken over, so the boxes and the score agree.
  useEffect(() => {
    const inputs = root.current?.querySelectorAll<HTMLInputElement>('input[data-statement]') ?? [];
    for (const input of inputs) {
      if (input.checked && input.dataset.statement) setTicked(input.dataset.statement, true);
    }
  }, []);

  useEffect(
    () => () => {
      if (timer.current) clearTimeout(timer.current);
      // The mark for the print stylesheet does not outlive the self-check: were a browser to send no
      // `afterprint`, a print of the next page the reader opens would otherwise come out empty.
      delete document.documentElement.dataset.print;
    },
    [],
  );

  useEffect(() => {
    if (copyState === 'manual') manual.current?.select();
  }, [copyState]);

  const copy = async () => {
    if (timer.current) clearTimeout(timer.current);
    try {
      if (typeof navigator === 'undefined' || !navigator.clipboard) throw new Error('no clipboard');
      await navigator.clipboard.writeText(summary);
      setCopyState('copied');
      timer.current = setTimeout(() => setCopyState('idle'), 2000);
    } catch {
      // No clipboard here, or it was refused: show the text so it can be selected by hand.
      setCopyState('manual');
    }
  };

  const print = () => {
    const page = document.documentElement;
    page.dataset.print = SELF_CHECK_ID;
    const done = () => {
      delete page.dataset.print;
    };
    window.addEventListener('afterprint', done, { once: true });
    window.print();
  };

  const keepPage = (event: FormEvent) => event.preventDefault();

  return (
    <div id={SELF_CHECK_ID} className={styles.check} ref={root} data-self-check>
      <h3 className={styles.title}>{readinessTitle}</h3>
      <p className={styles.lead}>{readinessLead}</p>
      <p className={styles.note}>{readinessNote}</p>

      <form className={styles.groups} autoComplete="off" onSubmit={keepPage}>
        {groups.map((group) => (
          <fieldset key={group.question.id} className={styles.group} data-question={group.question.id}>
            <legend className={styles.groupTitle}>{group.question.title}</legend>
            <ul className={styles.statements}>
              {group.statements.map((statement) => (
                <li key={statement.id} className={styles.statement}>
                  <input
                    type="checkbox"
                    className={styles.box}
                    id={`check-${statement.id}`}
                    data-statement={statement.id}
                    checked={ticked.has(statement.id)}
                    onChange={(event) => setTicked(statement.id, event.currentTarget.checked)}
                    aria-describedby={`where-${statement.id}`}
                  />
                  <div className={styles.statementBody}>
                    <label htmlFor={`check-${statement.id}`} className={styles.statementText}>
                      {statement.text}
                    </label>
                    <p className={styles.where} id={`where-${statement.id}`}>
                      In this repository: <ShownBy statement={statement} />.
                    </p>
                    <p className={styles.where}>
                      Behind it: <BehindLink statement={statement} />
                      {hasOwnSource(statement) &&
                        statement.sources.map((source) => (
                          <Fragment key={githubUrl(source)}>
                            {' '}
                            (<SmallSource source={source} context={statement.text} />)
                          </Fragment>
                        ))}
                      .
                    </p>
                  </div>
                </li>
              ))}
            </ul>
          </fieldset>
        ))}
      </form>

      <noscript>
        <p className={styles.noScript} data-self-check-no-script>
          {readinessNoScriptNote}
        </p>
      </noscript>

      <div className={styles.result} data-self-check-result>
        <p className={styles.score} role="status">
          True today: <strong data-score>{`${score.ticked} of ${score.total}`}</strong>
        </p>
        <ul className={styles.bars}>
          {score.groups.map((group) => (
            <li key={group.questionId} className={styles.bar} data-question={group.questionId}>
              <span className={styles.barTitle}>{group.title}</span>
              <ScorePips ticked={group.ticked} total={group.total} className={styles.pips} />
              <span className={styles.barCount}>{`${group.ticked} of ${group.total}`}</span>
            </li>
          ))}
        </ul>

        <div className={styles.next} data-self-check-next>
          <h4 className={styles.nextTitle}>Do these next</h4>
          {next.length > 0 ? (
            <ol className={styles.nextList}>
              {next.map((statement) => (
                <li key={statement.id}>
                  {statement.text}{' '}
                  <span className={styles.nextWhere}>
                    In this repository: <ShownBy statement={statement} />.
                  </span>
                </li>
              ))}
            </ol>
          ) : (
            <p className={styles.nextNone}>Every statement is ticked. Nothing is left on this list.</p>
          )}
        </div>

        <div className={styles.actions} data-self-check-actions>
          <Button variant="secondary" size="sm" onClick={copy}>
            {copyState === 'copied' ? 'Copied' : 'Copy summary'}
          </Button>
          <Button variant="secondary" size="sm" onClick={print}>
            Print
          </Button>
          <Button variant="ghost" size="sm" onClick={clearTicked} disabled={score.ticked === 0}>
            Clear ticks
          </Button>
          <span role="status" className="visually-hidden">
            {copyState === 'copied' ? 'Summary copied to the clipboard' : ''}
          </span>
        </div>

        {copyState === 'manual' && (
          <div className={styles.manual} data-self-check-manual>
            <label htmlFor="self-check-summary">
              Copying is not available in this browser. Select the summary and copy it by hand.
            </label>
            <textarea id="self-check-summary" ref={manual} readOnly rows={8} value={summary} />
          </div>
        )}
      </div>
    </div>
  );
}
