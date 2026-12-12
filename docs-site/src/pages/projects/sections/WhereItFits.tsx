import { Fragment, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { Card } from '../../../components/Card';
import { modulesPhrase, ROUTE_ROLE_LABELS, type ServedRoute } from '../../../content/adoptionRoutes';
import { getProjectById, type ProjectId } from '../../../content/data';
import { byPosture, neighbourPhrase, whereItFits, whereItFitsNote } from '../../../content/whereItFits';
import { PATHS, projectPath } from '../../../paths';
import { PostureBadge } from '../../concepts/PostureMatrix';
import { Section } from './shared';
import styles from './WhereItFits.module.css';

/** What a project is on a route. The Workshop's role names the modules that try the route. */
function roleText({ route, role }: ServedRoute): string {
  const label = ROUTE_ROLE_LABELS[role];
  return role === 'practice' ? `${label}, ${modulesPhrase(route.practice.modules)}` : label;
}

/** "a", "a and b", "a, b and c" for elements: the separators a sentence puts between the items of a list. */
function Listed({ items }: { items: Array<{ key: string; node: ReactNode }> }) {
  return (
    <>
      {items.map((item, index) => (
        <Fragment key={item.key}>
          {index > 0 && (index === items.length - 1 ? ' and ' : ', ')}
          {item.node}
        </Fragment>
      ))}
    </>
  );
}

/**
 * "Where it fits": the routes a project serves, the questions it helps to answer and the projects
 * beside it on those routes. Every line is read from `whereItFits`, which reads the routes, the
 * three questions and the capability matrix, so this page cannot say something those do not. A
 * capability is shown with the posture its cell in the matrix has, and each link opens the place
 * that shows what the line rests on.
 */
export function WhereItFitsSection({ projectId }: { projectId: ProjectId }) {
  const { routes, answers, neighbours } = whereItFits(projectId);
  const several = routes.length > 1;
  return (
    <Section id="where-it-fits" title="Where it fits">
      <Card className={styles.card} data-where-it-fits={projectId}>
        <dl className={styles.rows}>
          <div className={styles.row}>
            <dt className={styles.label}>{several ? 'Routes it serves' : 'Route it serves'}</dt>
            <dd className={styles.value}>
              <ul className={styles.list}>
                {routes.map((served) => (
                  <li key={served.route.id} data-fit-route={served.route.id}>
                    <Link to={`${PATHS.whichProject}#route-${served.route.id}`}>
                      Route {served.route.number}: {served.route.name}
                    </Link>{' '}
                    <span className={styles.aside}>({roleText(served)})</span>
                  </li>
                ))}
              </ul>
            </dd>
          </div>

          <div className={styles.row}>
            <dt className={styles.label}>Helps to answer</dt>
            <dd className={styles.value}>
              <ul className={styles.list}>
                {answers.map((answer) => (
                  <li key={answer.question.id} data-fit-question={answer.question.id}>
                    <Link to={`${PATHS.conceptsAgentFactory}#question-${answer.question.id}`}>{answer.question.title}</Link>
                    <span className={styles.aside}>
                      , with{' '}
                      {byPosture(answer).map((group, index) => (
                        <Fragment key={group.posture}>
                          {index > 0 && '; '}
                          <Listed
                            items={group.capabilities.map((capability) => ({
                              key: capability.id,
                              node: (
                                <Link to={`${PATHS.conceptsCapabilityContracts}#matrix-${capability.id}`}>
                                  {capability.name}
                                  <span className="visually-hidden"> in the capability matrix</span>
                                </Link>
                              ),
                            }))}
                          />{' '}
                          <PostureBadge posture={group.posture} />
                        </Fragment>
                      ))}
                    </span>
                  </li>
                ))}
              </ul>
            </dd>
          </div>

          <div className={styles.row}>
            <dt className={styles.label}>{several ? 'On the same routes' : 'On the same route'}</dt>
            <dd className={styles.value}>
              <ul className={styles.list}>
                {neighbours.map((neighbour) => (
                  <li key={neighbour.projectId} data-fit-neighbour={neighbour.projectId}>
                    <Link to={projectPath(neighbour.projectId)}>
                      {getProjectById(neighbour.projectId)?.shortName ?? neighbour.projectId}
                    </Link>
                    <span className={styles.aside}>: {neighbourPhrase(neighbour)}</span>
                  </li>
                ))}
              </ul>
            </dd>
          </div>
        </dl>
        <p className={styles.note}>{whereItFitsNote}</p>
      </Card>
    </Section>
  );
}
