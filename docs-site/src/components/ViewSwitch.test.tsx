import { render, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { ViewSwitch, type SwitchedView } from './ViewSwitch';

const TWO: SwitchedView[] = [
  { id: 'project', label: 'By project', content: <p>The table</p> },
  { id: 'layer', label: 'By layer', content: <p>The layers</p> },
];

describe('<ViewSwitch>', () => {
  it('offers the views as one group of radio buttons, the first checked', () => {
    render(<ViewSwitch name="demo-view" legend="Show the demo" views={TWO} />);
    const group = screen.getByRole('group', { name: 'Show the demo' });
    const options = within(group).getAllByRole('radio') as HTMLInputElement[];
    expect(options.map((option) => option.value)).toEqual(['project', 'layer']);
    expect(options.map((option) => option.checked)).toEqual([true, false]);
    expect(options.map((option) => option.id)).toEqual(['demo-view-project', 'demo-view-layer']);
    // One name, so the browser keeps one option checked and the arrow keys move between them.
    expect(new Set(options.map((option) => option.name))).toEqual(new Set(['demo-view']));
    expect(within(group).getByRole('radio', { name: 'By layer' })).toBe(options[1]);
  });

  it('keeps each option straight before its label, where the stylesheet looks for it', () => {
    const { container } = render(<ViewSwitch name="demo-view" legend="Show the demo" views={TWO} />);
    const inputs = Array.from(container.querySelectorAll<HTMLInputElement>('input[type="radio"]'));
    expect(inputs).toHaveLength(2);
    inputs.forEach((input, index) => {
      const label = input.nextElementSibling as HTMLLabelElement;
      expect(label.tagName).toBe('LABEL');
      expect(label.htmlFor).toBe(input.id);
      expect(input.dataset.index).toBe(String(index));
      // Hidden from sight, not from the keyboard or from assistive technology.
      expect(input).toHaveClass('visually-hidden');
      expect(input).not.toHaveAttribute('hidden');
      // The switch is a direct child of the container and the option a direct child of the switch.
      expect(input.parentElement?.tagName).toBe('FIELDSET');
      expect(input.parentElement?.parentElement).toBe(container.firstElementChild);
    });
  });

  it('puts every view in the page as a child of the container, in the order of the options', () => {
    const { container } = render(<ViewSwitch name="demo-view" legend="Show the demo" views={TWO} data-demo />);
    const root = container.firstElementChild as HTMLElement;
    expect(root).toHaveAttribute('data-view-switch');
    expect(root).toHaveAttribute('data-demo');
    expect(root.dataset.align).toBe('start');
    const views = Array.from(root.querySelectorAll<HTMLElement>(':scope > [data-view]'));
    expect(views.map((view) => view.dataset.view)).toEqual(['project', 'layer']);
    expect(views.map((view) => view.dataset.index)).toEqual(['0', '1']);
    expect(views[0]).toHaveTextContent('The table');
    expect(views[1]).toHaveTextContent('The layers');
  });

  it('takes a third view and a centred switch', () => {
    const three = [...TWO, { id: 'route', label: 'By route', content: <p>The routes</p> }];
    const { container } = render(<ViewSwitch name="demo-view" legend="Show the demo" views={three} align="center" />);
    expect((container.firstElementChild as HTMLElement).dataset.align).toBe('center');
    expect(container.querySelectorAll('input[type="radio"]')).toHaveLength(3);
    expect(container.querySelector('[data-view="route"]')).toHaveAttribute('data-index', '2');
  });

  it('asks the browser not to bring back an earlier choice when the page is loaded again', () => {
    const { container } = render(<ViewSwitch name="demo-view" legend="Show the demo" views={TWO} />);
    for (const input of Array.from(container.querySelectorAll('input[type="radio"]'))) {
      expect(input).toHaveAttribute('autocomplete', 'off');
    }
  });

  it('refuses one view, and more views than the stylesheet has rules for', () => {
    // Called as a function: the component has no hook, and a throw inside a render would be logged twice.
    expect(() => ViewSwitch({ name: 'demo-view', legend: 'Show the demo', views: TWO.slice(0, 1) })).toThrow(
      'two or three views',
    );
    const four = [...TWO, ...TWO.map((view) => ({ ...view, id: `${view.id}-again` }))];
    expect(() => ViewSwitch({ name: 'demo-view', legend: 'Show the demo', views: four })).toThrow('two or three views');
  });
});
