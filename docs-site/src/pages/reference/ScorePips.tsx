import styles from './ScorePips.module.css';

/**
 * One pip for each statement of a group, a filled one for each that is ticked. Decorative: the
 * words beside it ("3 of 5") say the same, so it is hidden from assistive technology.
 */
export function ScorePips({ ticked, total, className }: { ticked: number; total: number; className?: string }) {
  return (
    <span className={[styles.pips, className].filter(Boolean).join(' ')} aria-hidden="true" data-pips={ticked}>
      {Array.from({ length: total }, (_, index) => (
        <span key={index} className={styles.pip} data-on={index < ticked ? '' : undefined} />
      ))}
    </span>
  );
}
