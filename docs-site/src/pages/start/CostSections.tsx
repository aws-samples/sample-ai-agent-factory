import { Link } from 'react-router-dom';
import { Card } from '../../components/Card';
import { Section } from '../../components/Section';
import { Sources } from '../../components/Sources';
import {
  billedCostLimitation,
  billedCostNote,
  COST_CAPABILITY_ID,
  costControls,
  costControlsLead,
  costControlsTitle,
  costDrivers,
  costLayers,
  costLayersLead,
  costLayersTitle,
  teardownDocumented,
  teardownNoteTitle,
} from '../../content/costControls';
import { getProjectById } from '../../content/data';
import { githubUrl, type Source } from '../../content/facts';
import type { MatrixCell } from '../../content/matrix';
import { PATHS, projectPath } from '../../paths';
import { PostureBadge } from '../concepts/PostureMatrix';
import { SmallSource } from './shared';
import styles from './CostSections.module.css';

/** The fragments of the two sections, for the jump links of the page. */
export const COST_LAYERS_ID = 'where-cost-sits';
export const COST_CONTROLS_ID = 'cost-controls';

/** A cell's source followed by its evidence, one entry per distinct repository location. */
function cellSources(cell: MatrixCell): Source[] {
  const all = [...(cell.source ? [cell.source] : []), ...(cell.evidence ?? [])];
  return [...new Map(all.map((source) => [source.url ?? githubUrl(source), source])).values()];
}

/** The two layers of the Blueprint's cost model, as its README lists them. No price. */
export function CostLayersSection() {
  return (
    <Section id={COST_LAYERS_ID} title={costLayersTitle} lead={costLayersLead}>
      <div className={styles.layers}>
        {costLayers.map((layer) => (
          <Card key={layer.id} padding="lg" className={styles.layer} data-cost-layer={layer.id}>
            <h3 className={styles.layerName}>{layer.name}</h3>
            <p className={styles.carriedFor}>{layer.carriedFor}</p>
            <ul className={styles.items}>
              {layer.items.map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
            <Sources sources={[layer.source]} className={styles.layerSource} />
          </Card>
        ))}
      </div>
      <p className={styles.prose}>
        {costDrivers.text} <SmallSource source={costDrivers.source} context="what cost depends on" />
      </p>
    </Section>
  );
}

/**
 * What each project has for cost: its cell in the Cost row of the capability matrix. Then the
 * billed cost view of the Blueprint's optional portal with what is not validated of it, and the
 * projects that document their teardown.
 */
export function CostControlsSection() {
  const limitation = billedCostLimitation();
  const tornDown = teardownDocumented();
  return (
    <Section id={COST_CONTROLS_ID} title={costControlsTitle} lead={costControlsLead}>
      <ul className={styles.controls}>
        {costControls().map((control) => {
          const project = getProjectById(control.projectId);
          if (!project) return null;
          const sources = cellSources(control.cell);
          return (
            <Card
              as="li"
              key={control.projectId}
              variant="accent"
              stage={project.stage}
              className={styles.control}
              data-cost-control={control.projectId}
              data-posture={control.cell.posture}
            >
              <div className={styles.controlHead}>
                <h3 className={styles.controlTitle}>
                  <Link to={projectPath(project.id)}>{project.shortName}</Link>
                </h3>
                <PostureBadge posture={control.cell.posture} />
              </div>
              <p className={styles.controlText}>{control.cell.text}</p>
              {sources.length > 0 && <Sources sources={sources} className={styles.controlSource} />}
            </Card>
          );
        })}
      </ul>
      <p className={styles.prose}>
        <Link to={`${PATHS.conceptsCapabilityContracts}#matrix-${COST_CAPABILITY_ID}`}>
          The Cost row beside the other capabilities
        </Link>
      </p>

      <div className={styles.notes}>
        <Card className={styles.note} data-cost-note="billed-cost">
          <h3 className={styles.noteTitle}>{billedCostNote.title}</h3>
          <p className={styles.condition}>{billedCostNote.condition}</p>
          <p>
            {billedCostNote.text} <Sources inline sources={billedCostNote.sources} />
          </p>
          <p className={styles.limit}>
            What is not validated of it:{' '}
            <Link to={`${PATHS.referenceSupportEnvelope}#${limitation.id}`}>{limitation.title ?? limitation.text}</Link>, on
            the support envelope page. What was validated is in{' '}
            <Link to={`${projectPath('blueprint')}#agent-factory-portal`}>the portal&apos;s envelope</Link>.
          </p>
        </Card>
        <Card className={styles.note} data-cost-note="teardown">
          <h3 className={styles.noteTitle}>{teardownNoteTitle}</h3>
          <p>
            Costs accrue while resources exist, so the way out counts as a cost control. Each of these projects
            documents how to tear it down. The commands, and what its documents say stays behind, are in its section
            below.
          </p>
          <ul className={styles.tornDown}>
            {tornDown.map((id) => (
              <li key={id}>
                <a href={`#${id}`}>{getProjectById(id)?.shortName ?? id}</a>
              </li>
            ))}
          </ul>
        </Card>
      </div>
    </Section>
  );
}
