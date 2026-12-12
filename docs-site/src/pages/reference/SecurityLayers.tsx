import { Link } from 'react-router-dom';
import { Card } from '../../components/Card';
import { Sources } from '../../components/Sources';
import { getProjectById, projects } from '../../content/data';
import { githubUrl, type Source } from '../../content/facts';
import { POSTURE_LABELS, type MatrixCell } from '../../content/matrix';
import {
  layerTally,
  noLimitationNote,
  resolveLayers,
  securityLayersLead,
  type LayerControl,
  type ResolvedLayer,
} from '../../content/securityLayers';
import { PATHS, projectPath } from '../../paths';
import { PostureBadge } from '../concepts/PostureMatrix';
import styles from './SecurityLayers.module.css';

const PROJECT_ORDER = projects.map((project) => project.id);

/** A cell's source followed by its evidence, one entry per distinct repository location. */
function cellSources(cell: MatrixCell): Source[] {
  const all = [...(cell.source ? [cell.source] : []), ...(cell.evidence ?? [])];
  return [...new Map(all.map((source) => [source.url ?? githubUrl(source), source])).values()];
}

/** The cells of one row of the matrix inside a layer, in the order of the projects. */
function cellsOfControl(layer: ResolvedLayer, controlId: string): LayerControl[] {
  return [...layer.controls, ...layer.notCovered]
    .filter((entry) => entry.controlId === controlId)
    .sort((a, b) => PROJECT_ORDER.indexOf(a.projectId) - PROJECT_ORDER.indexOf(b.projectId));
}

function ControlCell({ entry }: { entry: LayerControl }) {
  const project = getProjectById(entry.projectId);
  const sources = cellSources(entry.cell);
  return (
    <li className={styles.cell} data-posture={entry.cell.posture} data-project={entry.projectId}>
      <p className={styles.cellHead}>
        <Link to={projectPath(entry.projectId)} className={styles.project}>
          {project?.shortName ?? entry.projectId}
        </Link>
        <PostureBadge posture={entry.cell.posture} />
      </p>
      <p className={styles.cellText}>{entry.cell.text}</p>
      {sources.length > 0 && <Sources sources={sources} className={styles.cellSources} />}
    </li>
  );
}

function Layer({ layer }: { layer: ResolvedLayer }) {
  return (
    <Card as="li" padding="lg" className={styles.layer} data-layer={layer.id}>
      <div className={styles.layerHead}>
        <span className={styles.number} aria-hidden="true">
          {layer.number}
        </span>
        <div>
          <h3 className={styles.layerName}>
            <span className="visually-hidden">Layer {layer.number}: </span>
            {layer.name}
          </h3>
          <p className={styles.question}>{layer.question}</p>
        </div>
      </div>

      {layer.controlIds.map((controlId) => {
        const cells = cellsOfControl(layer, controlId);
        return (
          <div key={controlId} className={styles.control} data-control={controlId}>
            <h4 className={styles.controlName}>{cells[0]?.controlName}</h4>
            <ul className={styles.cells}>
              {cells.map((entry) => (
                <ControlCell key={entry.projectId} entry={entry} />
              ))}
            </ul>
          </div>
        );
      })}

      <div className={styles.yours} data-stays-with-you>
        <h4 className={styles.yoursTitle}>Stays with you</h4>
        {layer.limitations.length > 0 ? (
          <ul className={styles.limitations}>
            {layer.limitations.map((entry) => (
              <li key={entry.limitation.id}>
                <span className={styles.limitationProject}>{getProjectById(entry.projectId)?.shortName ?? entry.projectId}</span>
                <Link to={`${PATHS.referenceSupportEnvelope}#${entry.limitation.id}`}>
                  {entry.context && `${entry.context}: `}
                  {entry.label}
                </Link>
              </li>
            ))}
          </ul>
        ) : (
          <p className={styles.none}>{noLimitationNote}</p>
        )}
      </div>
    </Card>
  );
}

/**
 * The security controls by line of defence: the cells of the security matrix in the order a call
 * meets them, and under each layer the limitations that leave work with the reader. The counts on
 * top are counted from the same data.
 */
export function SecurityLayers() {
  const layers = resolveLayers();
  const tally = layerTally(layers);
  return (
    <div className={styles.layers} data-security-layers>
      <p className={styles.lead}>{securityLayersLead}</p>

      <dl className={styles.tally} data-layer-tally>
        <div className={styles.tallyItem}>
          <dt>Controls in the {projects.length} projects</dt>
          <dd data-tally="controls">{tally.controls}</dd>
        </div>
        {tally.byPosture.map((entry) => (
          <div key={entry.posture} className={styles.tallyItem}>
            <dt>{POSTURE_LABELS[entry.posture].label}</dt>
            <dd data-tally={entry.posture}>{entry.count}</dd>
          </div>
        ))}
        <div className={styles.tallyItem}>
          <dt>Not covered</dt>
          <dd data-tally="not-covered">{tally.notCovered}</dd>
        </div>
        <div className={styles.tallyItem}>
          <dt>Limitations that stay with you</dt>
          <dd data-tally="limitations">{tally.limitations}</dd>
        </div>
      </dl>

      <ol className={styles.list}>
        {layers.map((layer) => (
          <Layer key={layer.id} layer={layer} />
        ))}
      </ol>

      <p className={styles.foot}>
        Every limitation is quoted in full on the <Link to={PATHS.referenceSupportEnvelope}>support envelope</Link> page.
        A link above opens its card there.
      </p>
    </div>
  );
}
