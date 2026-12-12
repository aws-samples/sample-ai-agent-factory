import { Fragment } from 'react';
import { Link } from 'react-router-dom';
import { Card } from '../../components/Card';
import { Section } from '../../components/Section';
import { StageBadge } from '../../components/StageBadge';
import { getProjectById } from '../../content/data';
import { situationGroups, situationsIn, situationsLead, type ResolvedSituation, type SituationStep } from '../../content/situations';
import { FactValue } from './shared';
import styles from './start.module.css';

/** A step as a link: to a section of this page when it points here, to another page otherwise. */
function StepLink({ step, here }: { step: SituationStep; here: string }) {
  const [route, fragment] = step.to.split('#');
  if (route === here && fragment) return <a href={`#${fragment}`}>{step.text}</a>;
  return <Link to={step.to}>{step.text}</Link>;
}

function SituationItem({ situation, here }: { situation: ResolvedSituation; here: string }) {
  const project = getProjectById(situation.projectId);
  if (!project) return null;
  return (
    <Card as="li" id={`situation-${situation.id}`} variant="accent" stage={project.stage} padding="sm" className={styles.situation}>
      {/* A native disclosure: every answer is in the prerendered page and opens without script. */}
      <details className={styles.situationDetails} data-situation={situation.id}>
        <summary className={styles.situationSummary}>
          <span className={styles.situationSentence}>{situation.sentence}</span>
          <span className={styles.situationAnswer}>
            <span className="visually-hidden">Start with </span>
            <StageBadge stage={project.stage} label={`${project.stageNumber}. ${project.stageLabel}`} />
            <span className={styles.situationProject}>{project.shortName}</span>
          </span>
        </summary>
        <dl className={styles.situationFacts}>
          <div>
            <dt>Open</dt>
            <dd>
              <Link to={situation.path.startRoute}>{project.name}</Link>
            </dd>
          </div>
          <div>
            <dt>{situation.routes.length > 1 ? 'Your routes' : 'Your route'}</dt>
            <dd>
              {situation.routes.map((route, index) => (
                <Fragment key={route.id}>
                  {index > 0 && ', '}
                  <a href={`#route-${route.id}`}>
                    {route.number}. {route.shortName}
                  </a>
                </Fragment>
              ))}
            </dd>
          </div>
          <div>
            <dt>First step</dt>
            <dd>
              <StepLink step={situation.firstStep} here={here} />
            </dd>
          </div>
          <div>
            <dt>Then</dt>
            <dd>
              <StepLink step={situation.then} here={here} />
            </dd>
          </div>
          <div>
            <dt>Good to know</dt>
            <dd>
              <strong>{situation.factLabel}:</strong>{' '}
              <FactValue fact={situation.fact} label={situation.factLabel} project={project.shortName} noteMode="collapsed" />
            </dd>
          </div>
        </dl>
      </details>
    </Card>
  );
}

/** "By situation": eight sentences in two groups, each answered from data the site already checks. */
export function BySituation({ here }: { here: string }) {
  return (
    <Section id="by-situation" title="By situation" lead={situationsLead}>
      <div className={styles.situationGroups}>
        {situationGroups.map((group) => (
          <section key={group.id} aria-labelledby={`situations-${group.id}-heading`}>
            <h3 id={`situations-${group.id}-heading`} className={styles.situationGroupTitle}>
              {group.title}
            </h3>
            <ul className={styles.situationList}>
              {situationsIn(group.id).map((situation) => (
                <SituationItem key={situation.id} situation={situation} here={here} />
              ))}
            </ul>
          </section>
        ))}
      </div>
    </Section>
  );
}
