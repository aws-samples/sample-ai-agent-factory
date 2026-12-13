import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { hydrateRoot } from 'react-dom/client';
import { renderToString } from 'react-dom/server';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { SITE_NAME } from '../../components/metaCollector';
import { getProjectById } from '../../content/data';
import { githubUrl } from '../../content/facts';
import {
  nextStatements,
  readinessGroups,
  readinessLead,
  readinessNoScriptNote,
  readinessNote,
  readinessSummary,
  readinessTitle,
  type ResolvedStatement,
} from '../../content/readiness';
import { PATHS, projectPath, SELF_CHECK_ID } from '../../paths';
import { ReadinessCheck } from './ReadinessCheck';
import { clearTicked } from './readinessStore';

const groups = readinessGroups();
const all = groups.flatMap((group) => group.statements);
const NONE: ReadonlySet<string> = new Set();

function tree() {
  return (
    <MemoryRouter>
      <ReadinessCheck />
    </MemoryRouter>
  );
}

function renderCheck() {
  return render(tree()).container;
}

function box(container: HTMLElement, statement: ResolvedStatement): HTMLInputElement {
  return container.querySelector(`input[data-statement="${statement.id}"]`) as HTMLInputElement;
}

function score(container: HTMLElement): string | null | undefined {
  return container.querySelector('[data-score]')?.textContent;
}

function nextTexts(container: HTMLElement): string[] {
  return Array.from(container.querySelectorAll('[data-self-check-next] ol > li')).map((item) => item.textContent ?? '');
}

function setClipboard(value: unknown) {
  Object.defineProperty(navigator, 'clipboard', { value, configurable: true });
}

afterEach(() => {
  // The ticks live in a module, so every test leaves it empty.
  act(() => clearTicked());
  vi.useRealTimers();
  delete (navigator as { clipboard?: unknown }).clipboard;
  delete document.documentElement.dataset.print;
});

describe('<ReadinessCheck> the list', () => {
  it('is the block a link to the self-check lands on, under its own heading', () => {
    const container = renderCheck();
    const check = container.querySelector('[data-self-check]') as HTMLElement;
    expect(check.id).toBe(SELF_CHECK_ID);
    expect(within(check).getByRole('heading', { level: 3, name: readinessTitle })).toBeInTheDocument();
    expect(check).toHaveTextContent(readinessLead);
    expect(check).toHaveTextContent(readinessNote);
  });

  it('asks fifteen statements, five under each of the three questions, none ticked', () => {
    const container = renderCheck();
    expect(groups).toHaveLength(3);
    for (const group of groups) {
      const fieldset = screen.getByRole('group', { name: group.question.title });
      expect(fieldset).toHaveAttribute('data-question', group.question.id);
      const boxes = within(fieldset).getAllByRole('checkbox') as HTMLInputElement[];
      expect(boxes.map((input) => input.dataset.statement)).toEqual(group.statements.map((statement) => statement.id));
      expect(boxes).toHaveLength(5);
      for (const statement of group.statements) {
        // The statement is the name of its box.
        expect(within(fieldset).getByRole('checkbox', { name: statement.text })).toBe(box(container, statement));
      }
    }
    const boxes = Array.from(container.querySelectorAll<HTMLInputElement>('input[type="checkbox"]'));
    expect(boxes).toHaveLength(15);
    expect(boxes.filter((input) => input.checked)).toHaveLength(0);
    expect(new Set(boxes.map((input) => input.id)).size).toBe(15);
  });

  it('keeps a browser from bringing the ticks back after a reload', () => {
    const container = renderCheck();
    const form = container.querySelector('form') as HTMLFormElement;
    expect(form).toHaveAttribute('autocomplete', 'off');
    expect(form.querySelectorAll('input[type="checkbox"]')).toHaveLength(15);
    // Enter in the form must not leave the page.
    const submitted = new Event('submit', { bubbles: true, cancelable: true });
    act(() => {
      form.dispatchEvent(submitted);
    });
    expect(submitted.defaultPrevented).toBe(true);
  });

  it('says under each statement where the repository shows it, and describes the box with that line', () => {
    const container = renderCheck();
    for (const statement of all) {
      const input = box(container, statement);
      const where = container.querySelector(`[id="${input.getAttribute('aria-describedby')}"]`) as HTMLElement;
      expect(where.id).toBe(`where-${statement.id}`);
      expect(where.textContent).toMatch(/^In this repository: /);
      expect(statement.projectIds.length).toBeGreaterThan(0);
      for (const id of statement.projectIds) {
        expect(within(where).getByRole('link', { name: getProjectById(id)?.shortName })).toHaveAttribute('href', projectPath(id));
      }
      if (statement.condition) expect(where).toHaveTextContent(`, ${statement.condition}.`);
    }
  });

  it('links what stands behind each statement to the place on this site that holds it', () => {
    const container = renderCheck();
    for (const statement of all) {
      const item = box(container, statement).closest('li') as HTMLElement;
      const behind = within(item).getByText(/^Behind it:/) as HTMLElement;
      const label = statement.behind.replace(/\.$/, '');
      const link = within(behind).getByRole('link', { name: label });
      const { basis } = statement;
      const expected =
        basis.kind === 'control'
          ? `${PATHS.conceptsAgentFactory}#question-${statement.questionId}`
          : basis.kind === 'capability'
            ? `${PATHS.conceptsCapabilityContracts}#matrix-${basis.capabilityId}`
            : basis.kind === 'security'
              ? // The security controls are on the page the self-check is on: a link inside the page.
                '#controls'
              : basis.kind === 'fact'
                ? PATHS.costsAndCleanup
                : `${projectPath('blueprint')}#agent-factory-portal`;
      expect(link).toHaveAttribute('href', expected);
      // One sentence, one full stop.
      expect(behind.textContent?.endsWith('.')).toBe(true);
      expect(behind.textContent?.endsWith('..')).toBe(false);

      const own = basis.kind === 'control' || basis.kind === 'portal-rule';
      const sources = Array.from(behind.querySelectorAll<HTMLAnchorElement>('a[target="_blank"]'));
      if (own) {
        // One line of the repository stands behind the statement, and it is linked.
        expect(sources.map((source) => source.getAttribute('href'))).toEqual(statement.sources.map(githubUrl));
        for (const source of sources) expect(source).toHaveAccessibleName(`source for ${statement.text} (opens in new tab)`);
      } else {
        // A row of a matrix or the facts of every project: its sources are where the link leads.
        expect(sources).toHaveLength(0);
      }
    }
  });
});

describe('<ReadinessCheck> the result', () => {
  it('starts at none of fifteen, with three empty bars and the first statement of each group to take on', () => {
    const container = renderCheck();
    expect(score(container)).toBe('0 of 15');
    expect(container.querySelector('[data-self-check-result] [role="status"]')).toHaveTextContent('True today: 0 of 15');
    const bars = Array.from(container.querySelectorAll<HTMLElement>('[data-self-check-result] li[data-question]'));
    expect(bars.map((bar) => bar.dataset.question)).toEqual(groups.map((group) => group.question.id));
    bars.forEach((bar, index) => {
      expect(bar).toHaveTextContent(groups[index].question.title);
      expect(bar).toHaveTextContent('0 of 5');
      expect(bar.querySelector('[data-pips]')).toHaveAttribute('data-pips', '0');
    });
    expect(within(container).getByRole('heading', { level: 4, name: 'Do these next' })).toBeInTheDocument();
    const next = nextTexts(container);
    expect(next).toHaveLength(3);
    groups.forEach((group, index) => {
      expect(next[index].startsWith(group.statements[0].text)).toBe(true);
      expect(next[index]).toContain('In this repository: ');
    });
  });

  it('counts a tick in the score and in the bar of its group, and moves on to the next open statement', () => {
    const container = renderCheck();
    const first = groups[0].statements[0];
    fireEvent.click(box(container, first));
    expect(box(container, first).checked).toBe(true);
    expect(score(container)).toBe('1 of 15');
    const bars = Array.from(container.querySelectorAll<HTMLElement>('[data-self-check-result] li[data-question]'));
    expect(bars[0]).toHaveTextContent('1 of 5');
    expect(bars[0].querySelector('[data-pips]')).toHaveAttribute('data-pips', '1');
    expect(bars[0].querySelectorAll('[data-on]')).toHaveLength(1);
    expect(bars[1]).toHaveTextContent('0 of 5');
    expect(bars[2]).toHaveTextContent('0 of 5');

    const ticked = new Set([first.id]);
    const expected = nextStatements(ticked);
    expect(expected.map((statement) => statement.id)).not.toContain(first.id);
    const next = nextTexts(container);
    expect(next).toHaveLength(expected.length);
    expected.forEach((statement, index) => expect(next[index].startsWith(statement.text)).toBe(true));

    // A second click takes the tick back.
    fireEvent.click(box(container, first));
    expect(box(container, first).checked).toBe(false);
    expect(score(container)).toBe('0 of 15');
  });

  it('says that nothing is left once every statement is ticked', () => {
    const container = renderCheck();
    for (const statement of all) fireEvent.click(box(container, statement));
    expect(score(container)).toBe('15 of 15');
    expect(container.querySelector('[data-self-check-next] ol')).toBeNull();
    expect(container.querySelector('[data-self-check-next]')).toHaveTextContent(
      'Every statement is ticked. Nothing is left on this list.',
    );
    for (const bar of Array.from(container.querySelectorAll('[data-self-check-result] li[data-question]'))) {
      expect(bar).toHaveTextContent('5 of 5');
      expect(bar.querySelectorAll('[data-on]')).toHaveLength(5);
    }
  });

  it('clears every tick with one button, which has nothing to do while nothing is ticked', () => {
    const container = renderCheck();
    const clear = screen.getByRole('button', { name: 'Clear ticks' });
    expect(clear).toBeDisabled();
    fireEvent.click(box(container, all[0]));
    fireEvent.click(box(container, all[7]));
    expect(score(container)).toBe('2 of 15');
    expect(clear).toBeEnabled();
    fireEvent.click(clear);
    expect(score(container)).toBe('0 of 15');
    expect(Array.from(container.querySelectorAll<HTMLInputElement>('input[type="checkbox"]')).some((input) => input.checked)).toBe(
      false,
    );
    expect(clear).toBeDisabled();
  });

  it('keeps the ticks while the reader is on another page of the site and comes back', () => {
    const first = render(tree());
    fireEvent.click(box(first.container, all[3]));
    first.unmount();
    const container = renderCheck();
    expect(box(container, all[3]).checked).toBe(true);
    expect(score(container)).toBe('1 of 15');
  });

  it('takes over a box that was ticked before the script ran, so the boxes and the score agree', () => {
    const container = document.createElement('div');
    document.body.appendChild(container);
    // The markup of the prerendered page, parsed the way a browser parses it.
    container.append(document.createRange().createContextualFragment(renderToString(tree())));
    const early = all[4];
    // The reader ticks a box of the prerendered page while the script is still loading.
    box(container, early).click();
    expect(box(container, early).checked).toBe(true);
    let root: ReturnType<typeof hydrateRoot> | undefined;
    try {
      act(() => {
        root = hydrateRoot(container, tree());
      });
      expect(box(container, early).checked).toBe(true);
      expect(score(container)).toBe('1 of 15');
    } finally {
      // This root is not one the testing library knows, so it is taken down here.
      act(() => root?.unmount());
      container.remove();
    }
  });
});

describe('<ReadinessCheck> without script', () => {
  it('says in the prerendered page why there is no score, to a browser that runs no script only', () => {
    const html = renderToString(tree());
    const note = /<noscript>(.*?)<\/noscript>/s.exec(html)?.[1] ?? '';
    expect(note).toContain('data-self-check-no-script');
    // The apostrophes and the like are escaped in the markup; this sentence has none.
    expect(note).toContain(readinessNoScriptNote);
    // The line stands between the list and the result, where the score would be.
    expect(html.indexOf('</form>')).toBeLessThan(html.indexOf('<noscript>'));
    expect(html.indexOf('<noscript>')).toBeLessThan(html.indexOf('data-self-check-result'));
  });

  it('shows nothing of that line where the script runs', () => {
    const container = renderCheck();
    expect(container.querySelector('[data-self-check-no-script]')).toBeNull();
    expect(container).not.toHaveTextContent(readinessNoScriptNote);
    expect(container.querySelectorAll('noscript')).toHaveLength(1);
  });
});

describe('<ReadinessCheck> copy and print', () => {
  it('copies the summary of what the page shows and says so for two seconds', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    const writeText = vi.fn().mockResolvedValue(undefined);
    setClipboard({ writeText });
    const container = renderCheck();
    fireEvent.click(box(container, all[0]));
    fireEvent.click(box(container, all[5]));
    const button = screen.getByRole('button', { name: 'Copy summary' });
    await act(async () => {
      fireEvent.click(button);
    });
    const ticked = new Set([all[0].id, all[5].id]);
    expect(writeText).toHaveBeenCalledTimes(1);
    expect(writeText).toHaveBeenCalledWith(readinessSummary(ticked, SITE_NAME));
    expect(button).toHaveTextContent('Copied');
    // Said once more for a reader who does not see the button change.
    const said = within(container.querySelector('[data-self-check-actions]') as HTMLElement).getByRole('status');
    expect(said).toHaveTextContent('Summary copied to the clipboard');
    expect(said).toHaveClass('visually-hidden');
    expect(container.querySelector('[data-self-check-manual]')).toBeNull();

    act(() => {
      vi.advanceTimersByTime(2000);
    });
    expect(button).toHaveTextContent('Copy summary');
    expect(said).toHaveTextContent('');
  });

  it('puts into the summary only what the page shows: the score, the bars and the open statements', () => {
    const summary = readinessSummary(NONE, SITE_NAME);
    expect(summary.split('\n')[0]).toBe(`Production readiness self-check (${SITE_NAME})`);
    expect(summary).toContain('True today: 0 of 15');
    for (const statement of all) expect(summary).toContain(statement.text);
    expect(summary).not.toMatch(/https?:/);
  });

  it.each([
    ['there is no clipboard', undefined],
    ['the clipboard refuses', { writeText: () => Promise.reject(new Error('refused')) }],
  ])('shows the summary to copy by hand when %s', async (_case, clipboard) => {
    if (clipboard) setClipboard(clipboard);
    const container = renderCheck();
    fireEvent.click(box(container, all[1]));
    const button = screen.getByRole('button', { name: 'Copy summary' });
    await act(async () => {
      fireEvent.click(button);
    });
    expect(button).toHaveTextContent('Copy summary');
    const manual = container.querySelector('[data-self-check-manual]') as HTMLElement;
    const text = within(manual).getByLabelText(
      'Copying is not available in this browser. Select the summary and copy it by hand.',
    ) as HTMLTextAreaElement;
    expect(text.tagName).toBe('TEXTAREA');
    expect(text.readOnly).toBe(true);
    expect(text.value).toBe(readinessSummary(new Set([all[1].id]), SITE_NAME));
    // Selected, so one key press copies it.
    expect(text.selectionStart).toBe(0);
    expect(text.selectionEnd).toBe(text.value.length);

    // The text follows the ticks while it is shown.
    fireEvent.click(box(container, all[2]));
    expect(text.value).toBe(readinessSummary(new Set([all[1].id, all[2].id]), SITE_NAME));
  });

  it('prints the self-check alone: it marks the page for the print stylesheet and takes the mark off afterwards', () => {
    const print = vi.fn();
    vi.stubGlobal('print', print);
    try {
      renderCheck();
      expect(document.documentElement.dataset.print).toBeUndefined();
      fireEvent.click(screen.getByRole('button', { name: 'Print' }));
      expect(print).toHaveBeenCalledTimes(1);
      expect(document.documentElement.dataset.print).toBe(SELF_CHECK_ID);
      act(() => {
        window.dispatchEvent(new Event('afterprint'));
      });
      expect(document.documentElement.dataset.print).toBeUndefined();
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it('takes the mark off when the reader leaves the page, whether or not the browser said that the print is over', () => {
    const print = vi.fn();
    vi.stubGlobal('print', print);
    try {
      const view = render(tree());
      fireEvent.click(screen.getByRole('button', { name: 'Print' }));
      expect(document.documentElement.dataset.print).toBe(SELF_CHECK_ID);
      // No `afterprint` arrives, and the reader moves on to another page of the site.
      view.unmount();
      expect(document.documentElement.dataset.print).toBeUndefined();
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it('offers three actions and none of them is a submit button', () => {
    const container = renderCheck();
    const actions = container.querySelector('[data-self-check-actions]') as HTMLElement;
    const buttons = within(actions).getAllByRole('button');
    expect(buttons.map((button) => button.textContent)).toEqual(['Copy summary', 'Print', 'Clear ticks']);
    for (const button of buttons) expect(button).toHaveAttribute('type', 'button');
    // The actions stand outside the form, so nothing in the form can submit it.
    expect(actions.closest('form')).toBeNull();
  });
});
