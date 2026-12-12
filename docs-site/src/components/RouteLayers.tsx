import { ROUTE_OWNER_LABELS, routeCell, type AdoptionRoute, type RouteOwner } from '../content/adoptionRoutes';
import { CAPABILITY_LAYERS } from '../content/capabilityLayers';
import { getProjectById } from '../content/data';
import styles from './RouteLayers.module.css';

/** What the mark of an owner says, for a reader who cannot see it. */
function ownerText(owner: RouteOwner, projectName: string): string {
  return owner === 'sample' ? `in the sample, ${projectName}` : 'you run it';
}

/** The mark beside a capability: filled when the sample runs it, hollow when the reader does. Decorative. */
export function OwnerMark({ owner }: { owner: RouteOwner }) {
  return <span className={styles.mark} data-owner={owner} aria-hidden="true" />;
}

/** The two marks and what they mean on this route. */
export function RouteLegend({ route, className }: { route: AdoptionRoute; className?: string }) {
  const start = getProjectById(route.start.projectId);
  return (
    <ul
      className={[styles.legend, className].filter(Boolean).join(' ')}
      aria-label={`Legend of route ${route.number}`}
      data-stage={start?.stage}
    >
      <li className={styles.legendItem}>
        <OwnerMark owner="sample" />
        {ROUTE_OWNER_LABELS.sample}: {start?.shortName}
      </li>
      <li className={styles.legendItem}>
        <OwnerMark owner="reader" />
        {ROUTE_OWNER_LABELS.reader}
      </li>
    </ul>
  );
}

export interface RouteLayersProps {
  route: AdoptionRoute;
  className?: string;
}

/**
 * The ten capabilities in the five layers of the Home stack, each marked by who runs it on one
 * route. Who runs it is read from the capability matrix (`routeCell`), never written here. The
 * mark is decorative; the hidden text after each name says the same thing. The names are not
 * links: the page that shows the layers links to the comparison of the routes.
 */
export function RouteLayers({ route, className }: RouteLayersProps) {
  const start = getProjectById(route.start.projectId);
  const projectName = start?.shortName ?? route.start.projectId;
  return (
    <dl className={[styles.layers, className].filter(Boolean).join(' ')} data-route-layers={route.id} data-stage={start?.stage}>
      {CAPABILITY_LAYERS.map((layer) => (
        <div key={layer.id} className={styles.layer}>
          <dt className={styles.layerName}>{layer.name}</dt>
          <dd className={styles.layerBody}>
            <ul className={styles.capabilities}>
              {layer.capabilityIds.map((id) => {
                const cell = routeCell(route, id);
                return (
                  <li key={id} className={styles.capability} data-owner={cell.owner} data-capability={id}>
                    <OwnerMark owner={cell.owner} />
                    <span>{cell.capabilityName}</span>
                    <span className="visually-hidden">: {ownerText(cell.owner, projectName)}</span>
                  </li>
                );
              })}
            </ul>
          </dd>
        </div>
      ))}
    </dl>
  );
}
