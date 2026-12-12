import { Link } from 'react-router-dom';
import { ArrowRight, BookOpen, CalendarDays, Handshake, Users, type LucideIcon } from 'lucide-react';
import { Card } from '../../components/Card';
import { NumberedSteps } from '../../components/NumberedSteps';
import { Section } from '../../components/Section';
import {
  ADOPT_DONE_LABEL,
  adoptLead,
  adoptNote,
  adoptPhases,
  adoptPhasesLead,
  adoptPhasesTitle,
  adoptTitle,
  adoptWays,
  type AdoptLink,
  type AdoptWayId,
} from '../../content/adoptWays';
import { ADOPT_ID, ADOPT_PHASES_ID, PATHS } from '../../paths';
import { SmallSource } from './shared';
import styles from './AdoptWays.module.css';

/** One icon per way, always rendered aria-hidden beside its title. */
const WAY_ICONS: Record<AdoptWayId, LucideIcon> = {
  own: BookOpen,
  workshop: CalendarDays,
  partner: Handshake,
  'aws-team': Users,
};

/**
 * A link of the section. A part of this page is a plain link inside the page: the browser scrolls
 * to it, which a link of the router to the page it is already on does not.
 */
function SiteLink({ link, className, arrow = false }: { link: AdoptLink; className?: string; arrow?: boolean }) {
  const [page, fragment] = link.to.split('#');
  const content = (
    <>
      {link.label}
      {arrow && <ArrowRight size={16} aria-hidden="true" />}
    </>
  );
  if (page === PATHS.start && fragment) {
    return (
      <a href={`#${fragment}`} className={className}>
        {content}
      </a>
    );
  }
  return (
    <Link to={link.to} className={className}>
      {content}
    </Link>
  );
}

/**
 * "Four ways to adopt" on Get started: four cards, then the five phases. The ways and the phases
 * are this site's proposal, and the section says so. Every word of it comes from
 * `content/adoptWays.ts`.
 */
export function AdoptWaysSection() {
  return (
    <Section id={ADOPT_ID} title={adoptTitle} lead={adoptLead}>
      <ul className={styles.ways}>
        {adoptWays.map((way) => {
          const Icon = WAY_ICONS[way.id];
          return (
            <Card as="li" key={way.id} reveal className={styles.way} data-adopt-way={way.id}>
              <span className={styles.wayIcon} aria-hidden="true">
                <Icon size={20} />
              </span>
              <h3 className={styles.wayTitle}>{way.title}</h3>
              <p className={styles.wayText}>
                {way.text}
                {way.sources.map((source) => (
                  <span key={source.quote} className={styles.waySource}>
                    {' '}
                    <SmallSource source={source} context={way.title} />
                  </span>
                ))}
              </p>
              <SiteLink link={way.link} className={styles.wayLink} arrow />
            </Card>
          );
        })}
      </ul>
      <p className={styles.note}>{adoptNote}</p>

      <section id={ADOPT_PHASES_ID} className={styles.phases} aria-labelledby={`${ADOPT_PHASES_ID}-heading`}>
        <h3 id={`${ADOPT_PHASES_ID}-heading`} className={styles.phasesTitle}>
          {adoptPhasesTitle}
        </h3>
        <p className={styles.phasesLead}>{adoptPhasesLead}</p>
        <NumberedSteps connector className={styles.phaseList} data-adopt-phases>
          {adoptPhases.map((phase) => (
            <NumberedSteps.Item key={phase.id} title={phase.title} data-adopt-phase={phase.id}>
              <p>{phase.work}</p>
              <p className={styles.done}>
                <strong className={styles.doneLabel}>{ADOPT_DONE_LABEL}</strong> {phase.done}
              </p>
              <ul className={styles.phaseLinks}>
                {phase.links.map((link) => (
                  <li key={link.to}>
                    <SiteLink link={link} />
                  </li>
                ))}
              </ul>
            </NumberedSteps.Item>
          ))}
        </NumberedSteps>
      </section>
    </Section>
  );
}
