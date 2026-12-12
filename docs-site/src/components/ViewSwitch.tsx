import { Fragment, type HTMLAttributes, type ReactNode } from 'react';
import styles from './ViewSwitch.module.css';

/** One way to read the same content. */
export interface SwitchedView {
  /** Short id: the radio button gets `${name}-${id}` and the view `data-view={id}`. */
  id: string;
  /** The option's label in the switch. */
  label: string;
  content: ReactNode;
}

export interface ViewSwitchProps extends Omit<HTMLAttributes<HTMLDivElement>, 'className' | 'children'> {
  /** Name of the radio group, unique on the page. */
  name: string;
  /** What the switch changes, for assistive technology ("Show the security controls"). */
  legend: string;
  /** Two or three views. The first is shown when the page loads. */
  views: readonly SwitchedView[];
  /** Where the switch sits above the views. */
  align?: 'start' | 'center';
  className?: string;
}

/**
 * Two or three views of the same content, one at a time.
 *
 * The switch is a group of radio buttons and the stylesheet shows the view of the checked one, so
 * every view is in the prerendered page and the switch works before any script has run. A view
 * that is not chosen is `display: none`: it is out of the tab order and out of the accessibility
 * tree. A browser that does not know `:has()` keeps the first view and shows no switch.
 *
 * The options have autocomplete off, so a browser does not bring back an earlier choice when the
 * page is loaded again: a page always opens on its first view, where links from other pages land.
 */
export function ViewSwitch({ name, legend, views, align = 'start', className, ...rest }: ViewSwitchProps) {
  if (views.length < 2 || views.length > 3) throw new Error('ViewSwitch takes two or three views');
  return (
    <div {...rest} className={[styles.views, className].filter(Boolean).join(' ')} data-view-switch data-align={align}>
      <fieldset className={styles.switch}>
        <legend className="visually-hidden">{legend}</legend>
        {views.map((view, index) => (
          <Fragment key={view.id}>
            <input
              className={`visually-hidden ${styles.input}`}
              type="radio"
              name={name}
              id={`${name}-${view.id}`}
              value={view.id}
              data-index={index}
              defaultChecked={index === 0}
              autoComplete="off"
            />
            <label className={styles.label} htmlFor={`${name}-${view.id}`}>
              {view.label}
            </label>
          </Fragment>
        ))}
      </fieldset>

      {views.map((view, index) => (
        <div key={view.id} className={styles.view} data-view={view.id} data-index={index}>
          {view.content}
        </div>
      ))}
    </div>
  );
}
