import { ArrowRight } from 'lucide-react';
import { Link } from 'react-router-dom';
import { RouteCard } from '../../components/RouteCard';
import { ViewSwitch } from '../../components/ViewSwitch';
import { adoptionRoutes, routesChooserLead } from '../../content/adoptionRoutes';
import { PATHS } from '../../paths';
import { CapabilityStack } from './CapabilityStack';
import styles from './CapabilityViews.module.css';

/**
 * The shared capabilities, by project or by route.
 *
 * `ViewSwitch` puts both views in the prerendered page and shows the one whose option is checked,
 * so the switch works before any script has run. The route view sits beside the stack, not inside
 * it, so the stack keeps its own counts.
 */
export function CapabilityViews() {
  return (
    <ViewSwitch
      name="capability-view"
      legend="Show the shared capabilities"
      align="center"
      data-capability-views
      views={[
        { id: 'project', label: 'By project', content: <CapabilityStack /> },
        {
          id: 'route',
          label: 'By route',
          content: (
            <div className={styles.routeView}>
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
          ),
        },
      ]}
    />
  );
}
