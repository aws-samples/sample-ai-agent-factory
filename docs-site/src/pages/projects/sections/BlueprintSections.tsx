import { Link } from 'react-router-dom';
import servicesSvg from '../../../../../enterprise-agentic-ai-platform-blueprint/assets/enterprise-agent-factory-aws-services.svg';
import conceptSvg from '../../../../../enterprise-agentic-ai-platform-blueprint/assets/enterprise-agent-factory-concept.svg';
import { Card } from '../../../components/Card';
import { DocImage } from '../../../components/DocImage';
import { ExternalLink } from '../../../components/ExternalLink';
import { FactsTable } from '../../../components/FactsTable';
import { Figure } from '../../../components/Figure';
import { NumberedSteps } from '../../../components/NumberedSteps';
import { ResponsiveTable } from '../../../components/ResponsiveTable';
import { SourceLink } from '../../../components/SourceLink';
import { docById, type DocEntry } from '../../../content/docs';
import { blueprintScps } from '../../../content/facts';
import { blob, tree } from '../../../content/links';
import {
  BLUEPRINT_PACKAGES_DIR,
  BLUEPRINT_TEMPLATES_DIR,
  blueprintFigures,
  GOLDEN_PATHS_SOURCE,
  goldenPaths,
  goldenPathsIntro,
  packageGroups,
} from '../../../content/projects/blueprint-golden-paths';
import {
  PORTAL_APPS_DIR,
  PORTAL_ENVELOPE_ANCHOR,
  PORTAL_EVIDENCE_DOC_IDS,
  PORTAL_GUIDE_DOC_ID,
  portalEnvelopeNote,
  portalEyebrow,
  portalFacts,
  portalIntro,
  portalLimitsPointer,
  portalNotValidated,
  portalPurpose,
  portalRules,
} from '../../../content/projects/blueprint-portal';
import { docLabel } from '../../../docs/docModules';
import { projectReadmePath } from '../../../paths';
import { PortalRoles, PortalRulesFirst, PortalViews } from './PortalOverview';
import { Section, Sources, TableCaption } from './shared';
import styles from './ProjectSections.module.css';

/** Hero figure: Figure 1 of the README with its editable source. */
export function BlueprintHero() {
  const figure = blueprintFigures.concept;
  return (
    <div>
      <div className={styles.heroFigure}>
        <DocImage src={conceptSvg} alt={figure.alt} width={1840} height={1380} loading="eager" fetchPriority="high" />
      </div>
      <p className={styles.heroDownload}>
        <ExternalLink href={blob(figure.drawio)}>Download the editable .drawio source of Figure 1</ExternalLink>
      </p>
    </div>
  );
}

/**
 * The opt-in Agent Factory Portal: what it is and what it is for, the three rules
 * that keep reading from becoming writing, its roles, three drawn views, the
 * envelope it was validated in, the rules it keeps and what is not validated live.
 * Every value links the
 * repository text behind it; the pages rendered from the guide and the evidence
 * records are linked at the end.
 */
function AgentFactoryPortalSection() {
  const guide = docById(PORTAL_GUIDE_DOC_ID);
  const records = PORTAL_EVIDENCE_DOC_IDS.map((id) => docById(id)).filter((doc): doc is DocEntry => doc !== undefined);
  return (
    <Section id="agent-factory-portal" title="Agent Factory Portal (opt-in)" eyebrow={portalEyebrow}>
      <p className={styles.prose}>
        {portalIntro.text} <SourceLink source={portalIntro.source} />
      </p>
      <p className={styles.prose}>
        {portalEnvelopeNote.text} <SourceLink source={portalEnvelopeNote.source} />
      </p>
      <p className={styles.prose}>
        {portalPurpose.text} <Sources inline sources={portalPurpose.sources} />
      </p>

      <PortalRulesFirst />
      <PortalRoles />
      <PortalViews />

      <h3>What was validated</h3>
      <FactsTable caption="Agent Factory Portal: validated envelope" rows={portalFacts} />

      <h3>Rules it keeps</h3>
      <ul className={styles.list}>
        {portalRules.map((rule) => (
          <li key={rule.id}>
            {rule.text} <Sources inline sources={rule.sources} />
          </li>
        ))}
      </ul>

      <h3>Not validated live</h3>
      <p className={styles.prose}>
        What the latest evidence record lists as not validated, item for item. Do not rely on these beyond their unit
        and conformance tests.
      </p>
      <ul className={styles.list}>
        {portalNotValidated.map((item) => (
          <li key={item.id}>
            {item.text} <Sources inline sources={item.sources} />
          </li>
        ))}
      </ul>
      <p className={styles.prose}>
        {portalLimitsPointer.text} <Sources inline sources={portalLimitsPointer.sources} />
      </p>

      <h3>Read the guide and the evidence</h3>
      <ul className={styles.list}>
        {guide && (
          <li>
            <Link to={guide.route}>{docLabel(guide)}</Link>: deployment, each opt-in, the request path, known limits
            and the support envelope.
          </li>
        )}
        <li>
          <Link to={`${projectReadmePath('blueprint')}#${PORTAL_ENVELOPE_ANCHOR}`}>
            The portal envelope in the rendered README
          </Link>
          : every validated line with the evidence record it rests on.
        </li>
        {records.map((record) => (
          <li key={record.id}>
            <Link to={record.route}>{docLabel(record)}</Link>
          </li>
        ))}
        <li>
          <ExternalLink href={tree(PORTAL_APPS_DIR)}>Browse the portal API and web application on GitHub</ExternalLink>
        </li>
      </ul>
    </Section>
  );
}

/** SCP list, golden paths, the opt-in portal and the repository map. */
export function BlueprintSections() {
  const packageCount = packageGroups.reduce((sum, group) => sum + group.packages.length, 0);
  return (
    <>
      <Section id="service-control-policies" title="Service control policies">
        <p className={styles.prose}>
          The Blueprint ships {blueprintScps.length} service control policies as TypeScript definitions. Each entry
          links to its source file. Where an entry carries a note, read it before using that policy.
        </p>
        <NumberedSteps stage="scale" dense>
          {blueprintScps.map((scp) => (
            <NumberedSteps.Item
              key={scp.id}
              title={
                <span className={styles.stepText}>
                  <code>{scp.id}</code> {scp.title}:{' '}
                  <SourceLink source={{ file: scp.file }}>{scp.file.split('/').pop()}</SourceLink>
                </span>
              }
            >
              {scp.note && (
                <p>
                  {scp.note.text} <Sources inline sources={scp.note.sources} />
                </p>
              )}
            </NumberedSteps.Item>
          ))}
        </NumberedSteps>
      </Section>

      <Section id="golden-paths" title="Golden paths">
        <p className={styles.prose}>
          {goldenPathsIntro.text} <SourceLink source={goldenPathsIntro.source} />
        </p>
        <ResponsiveTable className={styles.table}>
          <TableCaption>The {goldenPaths.length} templates under blueprints/, from README section 7</TableCaption>
          <thead>
            <tr>
              <th scope="col">Template</th>
              <th scope="col">Framework</th>
              <th scope="col">Best fit</th>
              <th scope="col">Enterprise contract</th>
            </tr>
          </thead>
          <tbody>
            {goldenPaths.map((path) => (
              <tr key={path.name}>
                <th scope="row">
                  <ExternalLink href={tree(`${BLUEPRINT_TEMPLATES_DIR}/${path.name}`)}>
                    <code>{path.name}</code>
                  </ExternalLink>
                </th>
                <td>{path.framework}</td>
                <td>{path.bestFit}</td>
                <td>{path.contract}</td>
              </tr>
            ))}
          </tbody>
        </ResponsiveTable>
        <Sources sources={[GOLDEN_PATHS_SOURCE]} />
      </Section>

      <AgentFactoryPortalSection />

      <Section id="repository-map" title="Repository map">
        <p className={styles.prose}>
          The packages/ folder holds {packageCount} packages. The groups below are a reading aid; the names are as in
          the repository. <ExternalLink href={tree(BLUEPRINT_PACKAGES_DIR)}>Browse packages/ on GitHub</ExternalLink>
        </p>
        <div className={styles.groups}>
          {packageGroups.map((group) => (
            <Card key={group.id} padding="sm" className={styles.group}>
              <h3>{group.name}</h3>
              <ul>
                {group.packages.map((name) => (
                  <li key={name}>
                    <code>{name}</code>
                  </li>
                ))}
              </ul>
            </Card>
          ))}
        </div>
      </Section>
    </>
  );
}

/** Figures section: Figure 2 of the README with its editable source. */
export function BlueprintFigures() {
  const figure = blueprintFigures.services;
  return (
    <Figure
      src={servicesSvg}
      alt={figure.alt}
      width={1920}
      height={1680}
      caption={
        <>
          {figure.caption} <SourceLink source={figure.sources[0]} />
        </>
      }
      download={{ href: blob(figure.drawio), label: 'Download the editable .drawio source' }}
    />
  );
}
