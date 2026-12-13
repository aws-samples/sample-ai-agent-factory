import { Fragment } from 'react';
import { Link } from 'react-router-dom';
import { Card } from '../../components/Card';
import { SmallSource } from '../../components/Sources';
import { getProjectById } from '../../content/data';
import { githubUrl } from '../../content/facts';
import { resolvedGovernPath, type ResolvedStep, type StepComparison, type StepProject } from '../../content/governPath';
import { PATHS, projectPath } from '../../paths';
import { PostureBadge } from './PostureMatrix';
import styles from './GovernPath.module.css';

/** Where the reader compares the projects for a step: a row of a matrix on another page. */
function comparePath(target: StepComparison): string {
  if (target.kind === 'capability') return `${PATHS.conceptsCapabilityContracts}#matrix-${target.id}`;
  return `${PATHS.referenceSecurity}#matrix-${target.id}`;
}

function compareLabel(target: StepComparison): string {
  if (target.kind === 'capability') return `${target.name} in the capability matrix`;
  if (target.kind === 'security') return `${target.name} in the security controls`;
  return `${target.name}, under "Why the platform comes first"`;
}

/**
 * One project that shows a step. A project read from a matrix row carries the posture of its
 * cell, and the row linked under the step has its sources. A project read from a control of this
 * page carries the control's condition and its one source.
 */
function ShownBy({ entry, step }: { entry: StepProject; step: ResolvedStep }) {
  const project = getProjectById(entry.projectId);
  const name = project?.shortName ?? entry.projectId;
  return (
    <li className={styles.project} data-project={entry.projectId}>
      <Link to={projectPath(entry.projectId)}>{name}</Link>
      {entry.posture && <PostureBadge posture={entry.posture} />}
      {!entry.posture && (
        <span className={styles.condition}>
          {entry.condition}
          {entry.sources.map((source) => (
            <Fragment key={githubUrl(source)}>
              {' '}
              (<SmallSource source={source} context={`${step.title}, ${name}`} />)
            </Fragment>
          ))}
        </span>
      )}
    </li>
  );
}

/**
 * "How an agent is governed and observed": eight steps around an agent and, for each, the projects
 * where it can be seen. Which project shows a step is read from the matrices or from a control of
 * this page; nothing about a project is written in the component.
 *
 * The component belongs to the concept page: a step that points at one of the three questions
 * links the question's card on the same page.
 */
export function GovernPath() {
  const steps = resolvedGovernPath();
  return (
    <ol className={styles.path} data-govern-path>
      {steps.map((step) => (
        <Card as="li" key={step.id} reveal className={styles.step} data-step={step.id}>
          <div className={styles.head}>
            <span className={styles.number} aria-hidden="true">
              {step.number}
            </span>
            <h3 className={styles.title}>{step.title}</h3>
          </div>
          <p className={styles.text}>{step.text}</p>
          <div className={styles.shown}>
            <p className={styles.label}>Shown by</p>
            <ul className={styles.projects}>
              {step.shownBy.map((entry) => (
                <ShownBy key={entry.projectId} entry={entry} step={step} />
              ))}
            </ul>
          </div>
          <p className={styles.compare}>
            <span className={styles.label}>Compare</span>
            {step.compare.map((target) =>
              target.kind === 'question' ? (
                // A question is a card of this page. A plain link inside the page: the browser scrolls to it,
                // which a link of the router to the page it is already on does not.
                <a key={`${target.kind}:${target.id}`} href={`#question-${target.id}`}>
                  {compareLabel(target)}
                </a>
              ) : (
                <Link key={`${target.kind}:${target.id}`} to={comparePath(target)}>
                  {compareLabel(target)}
                </Link>
              ),
            )}
          </p>
        </Card>
      ))}
    </ol>
  );
}
