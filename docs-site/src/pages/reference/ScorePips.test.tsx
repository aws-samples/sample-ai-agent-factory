import { render } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { ScorePips } from './ScorePips';

describe('<ScorePips>', () => {
  it('draws one pip for each statement and fills one for each tick, from the left', () => {
    const { container } = render(<ScorePips ticked={2} total={5} />);
    const pips = container.firstElementChild as HTMLElement;
    expect(pips.dataset.pips).toBe('2');
    const each = Array.from(pips.children) as HTMLElement[];
    expect(each).toHaveLength(5);
    expect(each.map((pip) => pip.hasAttribute('data-on'))).toEqual([true, true, false, false, false]);
  });

  it('is for the eye only: the words beside it say the same', () => {
    const { container } = render(<ScorePips ticked={0} total={5} />);
    const pips = container.firstElementChild as HTMLElement;
    expect(pips).toHaveAttribute('aria-hidden', 'true');
    expect(pips.textContent).toBe('');
    expect(pips.querySelectorAll('[data-on]')).toHaveLength(0);
  });

  it('fills every pip when everything is ticked and keeps a class it is given', () => {
    const { container } = render(<ScorePips ticked={5} total={5} className="beside" />);
    const pips = container.firstElementChild as HTMLElement;
    expect(pips).toHaveClass('beside');
    expect(pips.querySelectorAll('[data-on]')).toHaveLength(5);
  });
});
