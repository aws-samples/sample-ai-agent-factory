import { Check, ShieldCheck } from 'lucide-react';
import { Link } from 'react-router-dom';
import { Card } from '../../components/Card';
import { capabilities } from '../../content/data';
import { picture, pictureUses } from '../../content/platformPicture';
import { PATHS } from '../../paths';
import styles from './PlatformPicture.module.css';

/** A capability's display name, as the capability matrix writes it. */
function capabilityName(id: string): string {
  return capabilities.find((capability) => capability.id === id)?.name ?? id;
}

/**
 * The larger picture in which the repository sits: three ways an enterprise uses agents, the
 * platform all three land on, the data under it, and security around all of it. Each use names the
 * capabilities it needs from the platform. The platform is the one part marked as this repository.
 *
 * The Home story draws the same picture from the same content module, so the two cannot drift.
 */
export function PlatformPicture() {
  const { security, platform, data } = picture;
  return (
    <div className={styles.picture} data-platform-picture>
      <div className={styles.frame}>
        <p className={styles.frameHead}>
          <span className={styles.frameLabel}>
            <ShieldCheck size={16} aria-hidden="true" />
            {security.label}
          </span>
          {security.text}
        </p>

        <ul className={styles.uses}>
          {pictureUses.map((use) => (
            <Card as="li" key={use.id} corners className={styles.use} data-use={use.id}>
              <p className={styles.kicker}>{use.title}</p>
              <h3 className={styles.useTitle}>{use.agents}</h3>
              <p className={styles.useText}>{use.text}</p>
              <div className={styles.needs}>
                <span id={`picture-needs-${use.id}`}>Needs from the platform:</span>
                <ul className={styles.chips} aria-labelledby={`picture-needs-${use.id}`}>
                  {use.needs.map((id) => (
                    <li key={id} className={styles.chip}>
                      {capabilityName(id)}
                    </li>
                  ))}
                </ul>
              </div>
            </Card>
          ))}
        </ul>

        {/* Three short rules that join each use to the platform; they only line up in three columns. */}
        <div className={styles.joins} aria-hidden="true">
          <span />
          <span />
          <span />
        </div>

        <Card variant="tinted" tint="blue" className={styles.platform} data-picture-platform>
          <div>
            <p className={styles.kicker}>{platform.kicker}</p>
            <h3 className={styles.platformTitle}>{platform.title}</h3>
            <p className={styles.platformText}>
              {platform.text} <Link to={PATHS.conceptsCapabilityContracts}>The capability contracts</Link>
            </p>
          </div>
          <span className={styles.here}>
            <Check size={14} aria-hidden="true" />
            {platform.here}
          </span>
        </Card>

        <div className={styles.data}>
          <p className={styles.kicker}>{data.label}</p>
          <p className={styles.dataText}>
            {data.text} {data.inSamples}
          </p>
        </div>
      </div>

      <p className={styles.caption}>{picture.caption}</p>
    </div>
  );
}
