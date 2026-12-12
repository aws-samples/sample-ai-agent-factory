import { Link } from 'react-router-dom';
import { Card } from '../../components/Card';
import { ResponsiveTable } from '../../components/ResponsiveTable';
import { OwnerMark } from '../../components/RouteLayers';
import { Section } from '../../components/Section';
import { Sources } from '../../components/Sources';
import { StageBadge } from '../../components/StageBadge';
import {
  adoptionRoutes,
  listPhrase,
  ROUTE_OWNER_LABELS,
  routeCells,
  routesLadder,
  routesLead,
  routesNote,
  routesNoteSources,
  type AdoptionRoute,
  type RouteCell,
} from '../../content/adoptionRoutes';
import { capabilities, getProjectById, type Project } from '../../content/data';
import { CAPABILITY_CONTRACT_SOURCE } from '../../content/matrix';
import { projectPath } from '../../paths';
import { PostureBadge } from './PostureMatrix';
import styles from './RoutesSection.module.css';

/** "Tool Gateway, Identity and Policy Engine" from the cells of one owner, or a sentence when there are none. */
function capabilityNames(cells: RouteCell[], none: string): string {
  return cells.length === 0 ? none : listPhrase(cells.map((cell) => cell.capabilityName));
}

function projectOf(projectId: string): Project {
  const project = getProjectById(projectId);
  if (!project) throw new Error(`Unknown project "${projectId}"`);
  return project;
}

function RouteCard({ route }: { route: AdoptionRoute }) {
  const start = projectOf(route.start.projectId);
  const practice = projectOf(route.practice.projectId);
  const cells = routeCells(route);
  const inSample = cells.filter((cell) => cell.owner === 'sample');
  const yours = cells.filter((cell) => cell.owner === 'reader');
  return (
    <Card as="li" id={`route-${route.id}`} variant="accent" stage={start.stage} reveal className={styles.routeCard} data-route={route.id}>
      <p className={styles.routeNumber}>Route {route.number}</p>
      <h3 className={styles.routeName}>{route.name}</h3>
      <p className={styles.routeFits}>{route.fits}</p>
      <dl className={styles.routeFacts}>
        <div>
          <dt>Start with</dt>
          <dd>
            <p className={styles.routeProject}>
              <Link to={projectPath(start.id)}>{start.shortName}</Link>
              <StageBadge stage={start.stage} label={`${start.stageNumber}. ${start.stageLabel}`} />
            </p>
            <p>{route.start.text}</p>
            <Sources sources={route.start.sources} />
          </dd>
        </div>
        <div>
          <dt>{ROUTE_OWNER_LABELS.sample}</dt>
          <dd data-route-in-sample>{capabilityNames(inSample, 'None of the capabilities.')}</dd>
        </div>
        <div>
          <dt>{ROUTE_OWNER_LABELS.reader}</dt>
          <dd data-route-yours>{capabilityNames(yours, 'None. The sample implements every capability.')}</dd>
        </div>
        <div>
          <dt>Try it hands-on</dt>
          <dd>
            <p>
              <Link to={projectPath(practice.id)}>{practice.shortName}</Link>. {route.practice.text}
            </p>
            <Sources sources={route.practice.sources} />
          </dd>
        </div>
        {route.beside.map((entry) => {
          const project = projectOf(entry.projectId);
          return (
            <div key={entry.projectId}>
              <dt>Alongside</dt>
              <dd>
                <p>
                  <Link to={projectPath(project.id)}>{project.shortName}</Link>. {entry.text}
                </p>
                <Sources sources={entry.sources} />
              </dd>
            </div>
          );
        })}
      </dl>
    </Card>
  );
}

/**
 * One cell of the route table: the project whose sample runs the capability, with the posture
 * that project has in the capability matrix, or "You run it". The row header links to that matrix row.
 */
function RouteTableCell({ cell }: { cell: RouteCell }) {
  const project = projectOf(cell.projectId);
  return (
    <td className={styles.cell} data-owner={cell.owner} data-stage={project.stage} data-capability={cell.capabilityId}>
      <span className={styles.owner}>
        <OwnerMark owner={cell.owner} />
        {cell.owner === 'sample' ? project.shortName : ROUTE_OWNER_LABELS.reader}
      </span>
      {cell.owner === 'sample' && (
        <div className={styles.posture}>
          <PostureBadge posture={cell.cell.posture} />
        </div>
      )}
    </td>
  );
}

/**
 * "Three routes to the same contracts". Everything is in the prerendered page: three cards, one
 * table and one list, with no tabs and no script. Who runs a capability is read from the capability
 * matrix above this section (`routeCells`), so the two tables cannot disagree.
 */
export function RoutesSection() {
  const byRoute = adoptionRoutes.map((route) => ({ route, cells: routeCells(route) }));
  return (
    <Section id="routes" title="Three routes to the same contracts" lead={routesLead}>
      <ul className={styles.routeGrid}>
        {adoptionRoutes.map((route) => (
          <RouteCard key={route.id} route={route} />
        ))}
      </ul>

      <h3 id="routes-table-heading">Who runs each capability</h3>
      <p className={styles.tableLead}>
        A project name means that the sample runs the capability, with the posture it has in the matrix above. The contract in
        the last column does not change with the route. Where you run the capability, the contract is yours to hold.
      </p>
      <p className={styles.scrollHint}>The table is wider than the screen. Scroll it sideways to see every route.</p>
      <ResponsiveTable className={styles.table} data-route-table>
        <caption className={styles.caption}>Who runs each capability, by route</caption>
        <thead>
          <tr>
            <th scope="col" className={styles.rowHeader}>
              Capability
            </th>
            {adoptionRoutes.map((route) => (
              <th scope="col" key={route.id} className={styles.colHeader} data-stage={projectOf(route.start.projectId).stage}>
                <a href={`#route-${route.id}`}>
                  {route.number}. {route.shortName}
                </a>
              </th>
            ))}
            <th scope="col" className={styles.contractHeader}>
              Contract on every route
            </th>
          </tr>
        </thead>
        <tbody>
          {capabilities.map((capability, index) => (
            <tr key={capability.id}>
              <th scope="row" className={styles.rowHeader}>
                <a href={`#matrix-${capability.id}`}>
                  {capability.name}
                  <span className="visually-hidden">: its row in the capability matrix</span>
                </a>
              </th>
              {byRoute.map(({ route, cells }) => (
                <RouteTableCell key={route.id} cell={cells[index]} />
              ))}
              <td className={styles.contract}>{capability.contractNote}</td>
            </tr>
          ))}
        </tbody>
      </ResponsiveTable>
      <Sources sources={[CAPABILITY_CONTRACT_SOURCE]} label="Source of the contracts" />

      <h3 id="routes-next-heading">{routesLadder.title}</h3>
      <p className={styles.ladderLead}>{routesLadder.lead}</p>
      <ol className={styles.ladder}>
        {adoptionRoutes.map((route) => {
          const project = projectOf(route.next.projectId);
          return (
            <Card as="li" key={route.id} padding="sm" className={styles.ladderStep} data-route-next={route.id}>
              <p className={styles.routeNumber}>From route {route.number}</p>
              <p>{route.next.text}</p>
              <p className={styles.ladderProject}>
                <Link to={projectPath(project.id)}>{project.shortName}</Link>
                <StageBadge stage={project.stage} label={`${project.stageNumber}. ${project.stageLabel}`} />
              </p>
              <Sources sources={route.next.sources} />
            </Card>
          );
        })}
      </ol>

      <Card variant="tinted" tint="blue" padding="lg" className={styles.note}>
        <p>{routesNote}</p>
        <p>
          What it takes to replace a reference implementation is under <a href="#replacing">Replacing an implementation</a>.
        </p>
        <Sources sources={routesNoteSources} />
      </Card>
    </Section>
  );
}
