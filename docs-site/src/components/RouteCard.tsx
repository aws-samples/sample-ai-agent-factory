import { ArrowRight } from 'lucide-react';
import { Link } from 'react-router-dom';
import { modulesPhrase, type AdoptionRoute } from '../content/adoptionRoutes';
import { getProjectById } from '../content/data';
import { projectPath } from '../paths';
import { Card } from './Card';
import { RouteLayers, RouteLegend } from './RouteLayers';
import { SmallSource } from './Sources';
import { StageBadge } from './StageBadge';
import styles from './RouteCard.module.css';

export interface RouteCardProps {
  route: AdoptionRoute;
  /** Fragment id of the card, for links from the same page and from other pages. */
  id?: string;
  /** Also say when the route fits and where it can be tried hands-on. */
  detail?: boolean;
  /** For a card without the detail: where the card with the detail is. Adds a link at the foot. */
  moreTo?: string;
  /** Rise into place on scroll. */
  reveal?: boolean;
}

/**
 * One route as a card: its number and name, the project to start with, and the ten capabilities
 * marked by who runs them. The legend comes before the layers, so the two marks are explained
 * before they are used. Everything about who runs a capability is read from the capability matrix
 * by `RouteLayers`; this card writes nothing of its own about a project.
 *
 * The card is made to be read across: in a list whose cards sit side by side, the same line is at
 * the same height in every card, so a reader can compare one layer on the three routes.
 */
export function RouteCard({ route, id, detail = false, moreTo, reveal = false }: RouteCardProps) {
  const start = getProjectById(route.start.projectId);
  const practice = getProjectById(route.practice.projectId);
  if (!start || !practice) return null;
  // The lines of the card, counted for the stylesheet: cards that sit side by side share their rows.
  const rows = 5 + (detail ? 2 : 0) + (moreTo ? 1 : 0);
  return (
    <Card
      as="li"
      id={id}
      variant="accent"
      stage={start.stage}
      reveal={reveal}
      padding={detail ? 'md' : 'sm'}
      className={styles.card}
      data-route-card={route.id}
      data-rows={rows}
    >
      <p className={styles.number}>Route {route.number}</p>
      <h3 className={styles.name}>{route.name}</h3>
      {detail && <p className={styles.fits}>{route.fits}</p>}
      <p className={styles.start}>
        <strong>Start with:</strong> <Link to={projectPath(start.id)}>{start.shortName}</Link>
        <StageBadge stage={start.stage} label={`${start.stageNumber}. ${start.stageLabel}`} />
      </p>
      <RouteLegend route={route} />
      <RouteLayers route={route} />
      {detail && (
        <p className={styles.practice}>
          <strong>Try it hands-on:</strong> <Link to={projectPath(practice.id)}>{practice.shortName}</Link>,{' '}
          {modulesPhrase(route.practice.modules)}.{' '}
          <SmallSource source={route.practice.sources[0]} context={`trying route ${route.number} in the ${practice.shortName}`} />
        </p>
      )}
      {moreTo && (
        <p className={styles.more}>
          <Link to={moreTo}>
            Route {route.number} in detail
            <ArrowRight size={16} aria-hidden="true" />
          </Link>
        </p>
      )}
    </Card>
  );
}
