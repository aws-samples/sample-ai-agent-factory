import { Link } from 'react-router-dom';
import { Card } from '../../../components/Card';
import { NumberedSteps } from '../../../components/NumberedSteps';
import { SmallSource } from '../../../components/Sources';
import {
  agendaTitle,
  buildDayAgenda,
  buildDayDurationParts,
  buildDayDurations,
  buildDayLead,
  buildDayShorter,
  buildDayTitle,
  dayChecks,
  dayChecksNote,
  dayChecksTitle,
  moduleFiveNote,
  type AgendaItem,
  type AgendaLink,
} from '../../../content/buildDay';
import { BUILD_DAY_ID, projectPath } from '../../../paths';
import { FactValue } from '../../start/shared';
import { Section, Sources } from './shared';
import styles from './BuildDay.module.css';

/** The page this section is on: a link to a part of it is a plain link inside the page. */
const HERE = projectPath('workshop');

/**
 * A link of the section. A part of this page is a plain link inside the page: the browser scrolls
 * to it, which a link of the router to the page it is already on does not.
 */
function SiteLink({ link }: { link: AgendaLink }) {
  if (link.to.startsWith('#')) return <a href={link.to}>{link.label}</a>;
  const [page, fragment] = link.to.split('#');
  if (page === HERE && fragment) return <a href={`#${fragment}`}>{link.label}</a>;
  return <Link to={link.to}>{link.label}</Link>;
}

/** The name of a step: "Module 1: The Vision", with the time where the Workshop documents one. */
function StepTitle({ item }: { item: AgendaItem }) {
  return (
    <span className={styles.stepTitle}>
      <span>
        {item.name}: {item.title}
      </span>
      {item.time && (
        <span className={styles.stepTime}>
          {item.time.value}
          {item.time.source && (
            <>
              {' '}
              <SmallSource source={item.time.source} context={`the time of ${item.name}`} />
            </>
          )}
        </span>
      )}
    </span>
  );
}

/**
 * "Run it as a build day" on the Workshop page: the agenda, the list for whoever runs the day, and
 * the two durations the Workshop's documents give. Every word of it comes from
 * `content/buildDay.ts`, which reads the modules and the facts from the data the page already shows.
 */
export function BuildDaySection() {
  const agenda = buildDayAgenda();
  return (
    <Section id={BUILD_DAY_ID} title={buildDayTitle} lead={buildDayLead}>
      <div className={styles.day}>
        <div className={styles.agenda}>
          <h3 className={styles.partTitle}>{agendaTitle}</h3>
          <NumberedSteps stage="learn" connector data-build-day-agenda>
            {agenda.map((item) => (
              <NumberedSteps.Item key={item.id} title={<StepTitle item={item} />} data-agenda-item={item.id} data-kind={item.kind}>
                <p>
                  {item.summary}
                  {item.source && (
                    <>
                      {' '}
                      <SmallSource source={item.source} context={`${item.name}: ${item.title}`} />
                    </>
                  )}
                </p>
                {item.links && (
                  <ul className={styles.links}>
                    {item.links.map((link) => (
                      <li key={link.to}>
                        <SiteLink link={link} />
                      </li>
                    ))}
                  </ul>
                )}
              </NumberedSteps.Item>
            ))}
          </NumberedSteps>
          <p className={styles.note} data-build-day-note="module-5">
            {moduleFiveNote.text} <Sources inline sources={moduleFiveNote.sources} />
          </p>
        </div>

        <Card className={styles.checks} data-build-day-checks>
          <h3 className={styles.partTitle}>{dayChecksTitle}</h3>
          <ul className={styles.checkList}>
            {dayChecks.map((check) => (
              <li key={check.id} className={styles.check} data-day-check={check.id}>
                <p className={styles.checkTitle}>{check.title}</p>
                {/* A block: the fact's note opens as a disclosure with a paragraph inside. */}
                <div className={styles.checkFact}>
                  <FactValue fact={check.fact} label={check.title} project="Workshop" noteMode="collapsed" />
                </div>
                {check.also && (
                  <p className={styles.checkFact}>
                    {check.also.text} <SmallSource source={check.also.source} context={check.also.text} />
                  </p>
                )}
                {check.link && (
                  <p className={styles.checkLink}>
                    <SiteLink link={check.link} />
                  </p>
                )}
              </li>
            ))}
          </ul>
          <p className={styles.note}>
            {dayChecksNote} <a href="#at-a-glance">At a glance</a>
          </p>
        </Card>
      </div>

      <p className={styles.durations} data-build-day-durations>
        {buildDayDurationParts.lead} {buildDayDurationParts.guide}{' '}
        <SmallSource source={buildDayDurations.guide.source} context="the duration in the guide" />, and{' '}
        {buildDayDurationParts.readme}{' '}
        <SmallSource source={buildDayDurations.readme.source} context="the duration in the README" />.{' '}
        {buildDayDurations.advice}
      </p>
      <p className={styles.shorter}>
        {buildDayShorter.text} <SiteLink link={buildDayShorter.link} />
      </p>
    </Section>
  );
}
