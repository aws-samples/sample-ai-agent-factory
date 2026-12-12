import { ArrowRight } from 'lucide-react';
import { Button } from '../../components/Button';
import { RouteCard } from '../../components/RouteCard';
import { Section } from '../../components/Section';
import { Sources } from '../../components/Sources';
import { adoptionRoutes, ROUTE_ROLE_LABELS, routesChooserLead, routesNote, routesNoteSources, routesServedBy } from '../../content/adoptionRoutes';
import { getProjectById, type ProjectId } from '../../content/data';
import { PATHS } from '../../paths';
import styles from './start.module.css';

/**
 * The routes that name a project, each with the project's role on it, as links to the route cards
 * further down this page. Read from `routesServedBy`, so the list cannot differ from the cards.
 */
export function RoutesServed({ projectId }: { projectId: ProjectId }) {
  const project = getProjectById(projectId);
  return (
    <ul className={styles.routesServed} data-routes-served={projectId}>
      {routesServedBy(projectId).map(({ route, role }) => (
        <li key={route.id}>
          <a href={`#route-${route.id}`}>
            {route.number}. {route.shortName}
            <span className="visually-hidden">, route served by {project?.shortName}</span>
          </a>{' '}
          <span className={styles.routeRole}>({ROUTE_ROLE_LABELS[role]})</span>
        </li>
      ))}
    </ul>
  );
}

/** "By route": one card per route, with who runs each capability and the project to start with. */
export function ByRoute() {
  return (
    <Section
      id="by-route"
      title="By route"
      lead={routesChooserLead}
      actions={
        <Button variant="secondary" size="sm" to={`${PATHS.conceptsCapabilityContracts}#routes`} iconEnd={<ArrowRight size={16} />}>
          Compare the routes
        </Button>
      }
    >
      <ul className={styles.routeGrid}>
        {adoptionRoutes.map((route) => (
          <RouteCard key={route.id} route={route} id={`route-${route.id}`} detail reveal />
        ))}
      </ul>
      <p className={`${styles.meta} ${styles.matrixHint}`}>
        {routesNote} <Sources inline sources={routesNoteSources} />
      </p>
    </Section>
  );
}
