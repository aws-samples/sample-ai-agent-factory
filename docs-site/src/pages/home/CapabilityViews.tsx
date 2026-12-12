import { ArrowRight } from 'lucide-react';
import { Fragment } from 'react';
import { Link } from 'react-router-dom';
import { RouteCard } from '../../components/RouteCard';
import { adoptionRoutes, routesChooserLead } from '../../content/adoptionRoutes';
import { PATHS } from '../../paths';
import { CapabilityStack } from './CapabilityStack';
import styles from './CapabilityViews.module.css';

/** The two ways to read the shared capabilities. The first is shown when the page loads. */
const VIEWS = [
  { id: 'project', label: 'By project' },
  { id: 'route', label: 'By route' },
] as const;

/**
 * The shared capabilities, by project or by route.
 *
 * The switch is a pair of radio buttons and the stylesheet shows the view of the checked one, so
 * both views are in the prerendered page and the switch works before any script has run. The view
 * that is not chosen is `display: none`: it is out of the tab order and out of the accessibility
 * tree. The route view sits beside the stack, not inside it, so the stack keeps its own counts.
 */
export function CapabilityViews() {
  return (
    <div className={styles.views} data-capability-views>
      <fieldset className={styles.switch}>
        <legend className="visually-hidden">Show the shared capabilities</legend>
        {VIEWS.map((view, index) => (
          <Fragment key={view.id}>
            <input
              className={`visually-hidden ${styles.switchInput}`}
              type="radio"
              name="capability-view"
              id={`capability-view-${view.id}`}
              value={view.id}
              defaultChecked={index === 0}
            />
            <label className={styles.switchLabel} htmlFor={`capability-view-${view.id}`}>
              {view.label}
            </label>
          </Fragment>
        ))}
      </fieldset>

      <div className={styles.view} data-view="project">
        <CapabilityStack />
      </div>

      <div className={styles.view} data-view="route">
        <p className={styles.routeLead}>{routesChooserLead}</p>
        <ul className={styles.routes}>
          {adoptionRoutes.map((route) => (
            <RouteCard key={route.id} route={route} moreTo={`${PATHS.whichProject}#route-${route.id}`} />
          ))}
        </ul>
        <p className={styles.routeFoot}>
          <Link to={`${PATHS.conceptsCapabilityContracts}#routes`}>
            Compare who runs each capability on the three routes
            <ArrowRight size={16} aria-hidden="true" />
          </Link>
        </p>
      </div>
    </div>
  );
}
