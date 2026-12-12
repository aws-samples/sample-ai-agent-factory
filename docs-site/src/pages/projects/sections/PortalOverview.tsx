import { Card } from '../../../components/Card';
import {
  PORTAL_OPT_IN_LABELS,
  portalRoles,
  portalRolesNote,
  portalRulesFirst,
  portalRulesFirstTitle,
  portalViews,
  portalViewsNote,
  portalViewsTitle,
  type PortalRole,
  type PortalView,
} from '../../../content/projects/blueprint-portal';
import { Sources } from './shared';
import styles from './PortalOverview.module.css';

/**
 * The three rules that keep central visibility from becoming central write access, shown before
 * the envelope. They are three of the rules the full list under "Rules it keeps" carries.
 */
export function PortalRulesFirst() {
  return (
    <>
      <h3>{portalRulesFirstTitle}</h3>
      <ul className={styles.rules} data-portal-rules-first>
        {portalRulesFirst().map((rule) => (
          <Card as="li" key={rule.id} variant="tinted" tint="blue" className={styles.rule} data-rule={rule.id}>
            <p>{rule.text}</p>
            <Sources sources={rule.sources} className={styles.small} />
          </Card>
        ))}
      </ul>
    </>
  );
}

function Role({ role }: { role: PortalRole }) {
  return (
    <Card as="li" padding="sm" className={styles.role} data-role={role.id}>
      <div className={styles.roleHead}>
        <h4 className={styles.roleName}>
          <code>{role.id}</code>
        </h4>
        <p className={styles.persona}>{role.persona}</p>
      </div>
      <dl className={styles.roleFacts}>
        <div>
          <dt>Reads</dt>
          <dd>{role.reads}</dd>
        </div>
        <div>
          <dt>May decide</dt>
          <dd>
            {role.decisions.length > 0 ? (
              <ul className={styles.decisions}>
                {role.decisions.map((decision) => (
                  <li key={decision.optIn}>
                    <span className={styles.optIn}>{PORTAL_OPT_IN_LABELS[decision.optIn]}:</span> {decision.text}
                  </li>
                ))}
              </ul>
            ) : (
              'Nothing, with any opt-in.'
            )}
          </dd>
        </div>
      </dl>
      <Sources
        sources={[role.source, ...role.decisions.flatMap((decision) => decision.sources)]}
        className={styles.small}
      />
    </Card>
  );
}

/** The seven roles of the guide's tables: what each reads by default and what it may decide with an opt-in. */
export function PortalRoles() {
  return (
    <>
      <h3>What each role reads and may decide</h3>
      <ul className={styles.roles} data-portal-roles>
        {portalRoles.map((role) => (
          <Role key={role.id} role={role} />
        ))}
      </ul>
      <p className={styles.note}>
        {portalRolesNote.text} <Sources inline sources={portalRolesNote.sources} />
      </p>
    </>
  );
}

function View({ view }: { view: PortalView }) {
  return (
    <figure className={styles.view} data-portal-view={view.id}>
      <div className={styles.frame}>
        <h4 className={styles.viewTitle}>{view.title}</h4>
        {view.parts.map((part) => (
          <div key={part.title} className={styles.part}>
            <p className={styles.partTitle}>{part.title}</p>
            <ul className={styles.lines} data-compact={part.compact || undefined}>
              {part.lines.map((line) => (
                <li key={line.name}>
                  <span className={styles.lineName}>{line.name}</span>
                  {line.meaning && <span className={styles.lineMeaning}>{line.meaning}</span>}
                </li>
              ))}
            </ul>
            {part.note && <p className={styles.partNote}>{part.note}</p>}
          </div>
        ))}
      </div>
      <figcaption className={styles.caption}>
        <strong>Illustration.</strong> {view.text} <Sources inline sources={view.sources} />
      </figcaption>
    </figure>
  );
}

/**
 * Three views of the portal, each drawn from what the guide says the view holds. They are
 * illustrations and say so: no picture of a running portal is shown.
 */
export function PortalViews() {
  return (
    <>
      <h3>{portalViewsTitle}</h3>
      <div className={styles.views} data-portal-views>
        {portalViews.map((view) => (
          <View key={view.id} view={view} />
        ))}
      </div>
      <p className={styles.note}>{portalViewsNote}</p>
    </>
  );
}
