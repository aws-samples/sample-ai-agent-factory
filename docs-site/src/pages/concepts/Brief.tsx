import { Printer } from 'lucide-react';
import { Link } from 'react-router-dom';
import { Button } from '../../components/Button';
import { Card } from '../../components/Card';
import { SITE_NAME } from '../../components/metaCollector';
import { Section } from '../../components/Section';
import { Sources } from '../../components/Sources';
import { usePrintPart } from '../../components/usePrintPart';
import {
  BRIEF_PRINT_LABEL,
  briefFoot,
  briefKicker,
  briefLead,
  briefRows,
  briefTitle,
  briefUse,
  type BriefLink,
  type BriefRow,
} from '../../content/brief';
import { BRIEF_ID, BRIEF_SHEET_ID, PATHS } from '../../paths';
import styles from './Brief.module.css';

/**
 * A link of the brief. A part of the concept page, which the brief is on, is a plain link inside
 * the page: the browser scrolls to it, which a link of the router to the page it is already on
 * does not.
 */
function MoreLink({ link }: { link: BriefLink }) {
  const [page, fragment] = link.to.split('#');
  if (page === PATHS.conceptsAgentFactory && fragment) return <a href={`#${fragment}`}>{link.label}</a>;
  return <Link to={link.to}>{link.label}</Link>;
}

/** The short list under a row: numbered where its order is part of what it says. */
function RowItems({ row }: { row: BriefRow }) {
  if (!row.items) return null;
  const List = row.ordered ? 'ol' : 'ul';
  return (
    <List className={styles.items} data-ordered={row.ordered ? '' : undefined}>
      {row.items.map((item) => (
        <li key={item.text}>
          {item.name && <strong>{item.name}: </strong>}
          {item.text}
        </li>
      ))}
    </List>
  );
}

/**
 * "The idea on one page": the brief as a sheet, a button that prints the sheet alone, and beside it
 * how the brief is used. Every word comes from `content/brief.ts`.
 *
 * The links under a row and the lines beside the sheet are for the screen. On paper the sheet
 * carries its rows, its foot and the address of the site, which `styles/print.css` sees to.
 */
export function BriefSection() {
  const print = usePrintPart(BRIEF_SHEET_ID);
  const readme = [...briefRows.flatMap((row) => row.sources ?? []), ...briefFoot.sources, briefFoot.originSource];

  return (
    <Section
      id={BRIEF_ID}
      title={briefTitle}
      lead={briefLead}
      actions={
        <Button variant="secondary" size="sm" onClick={print} iconStart={<Printer size={16} />} className={styles.print} data-brief-print>
          {BRIEF_PRINT_LABEL}
        </Button>
      }
    >
      <div className={styles.layout}>
        <article id={BRIEF_SHEET_ID} className={styles.sheet} aria-labelledby={`${BRIEF_SHEET_ID}-title`} data-brief-sheet>
          <p id={`${BRIEF_SHEET_ID}-title`} className={styles.kicker}>
            <span>{SITE_NAME}</span>
            <span aria-hidden="true"> · </span>
            <span>{briefKicker}</span>
          </p>
          <dl className={styles.rows} data-brief-rows>
            {briefRows.map((row) => (
              <div key={row.id} className={styles.row} data-brief-row={row.id}>
                <dt className={styles.label}>{row.label}</dt>
                <dd className={styles.value}>
                  <p>{row.text}</p>
                  <RowItems row={row} />
                  <p className={styles.more} data-screen-only>
                    <span className={styles.moreLabel}>On this site:</span>
                    {row.more.map((link) => (
                      <MoreLink key={link.to} link={link} />
                    ))}
                  </p>
                </dd>
              </div>
            ))}
          </dl>
          <p className={styles.foot}>{briefFoot.text}</p>
          <p className={styles.origin}>
            {briefFoot.originLabel} <span className={styles.address}>{briefFoot.origin}</span>
          </p>
        </article>

        <Card className={styles.use} data-brief-use>
          <h3 className={styles.useTitle}>{briefUse.title}</h3>
          <ul className={styles.points}>
            {briefUse.points.map((point) => (
              <li key={point}>{point}</li>
            ))}
          </ul>
          <Sources sources={readme} label="The lines of the root README it restates" className={styles.useSources} />
        </Card>
      </div>
    </Section>
  );
}
