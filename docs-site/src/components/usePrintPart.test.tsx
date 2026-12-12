import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { usePrintPart } from './usePrintPart';

function PrintButton({ id }: { id: string }) {
  const print = usePrintPart(id);
  return (
    <button type="button" onClick={print}>
      Print {id}
    </button>
  );
}

const page = document.documentElement;
let print: ReturnType<typeof vi.fn>;

beforeEach(() => {
  print = vi.fn();
  vi.stubGlobal('print', print);
});

afterEach(() => {
  vi.unstubAllGlobals();
  delete page.dataset.print;
});

describe('usePrintPart', () => {
  it('names the part on the root element while the browser prints, and takes the mark off afterwards', () => {
    render(<PrintButton id="part" />);
    expect(page.dataset.print).toBeUndefined();
    fireEvent.click(screen.getByRole('button', { name: 'Print part' }));
    // The mark is set before the browser is asked: the print dialog reads the page as it is then.
    expect(print).toHaveBeenCalledTimes(1);
    expect(page.dataset.print).toBe('part');
    act(() => {
      window.dispatchEvent(new Event('afterprint'));
    });
    expect(page.dataset.print).toBeUndefined();
  });

  it('prints again after a first print', () => {
    render(<PrintButton id="part" />);
    const button = screen.getByRole('button', { name: 'Print part' });
    fireEvent.click(button);
    act(() => {
      window.dispatchEvent(new Event('afterprint'));
    });
    fireEvent.click(button);
    expect(print).toHaveBeenCalledTimes(2);
    expect(page.dataset.print).toBe('part');
  });

  it('takes its mark off when the component goes, whether or not the browser said that the print is over', () => {
    const view = render(<PrintButton id="part" />);
    fireEvent.click(screen.getByRole('button', { name: 'Print part' }));
    expect(page.dataset.print).toBe('part');
    view.unmount();
    expect(page.dataset.print).toBeUndefined();
  });

  it('leaves the mark of another part alone', () => {
    const first = render(<PrintButton id="first" />);
    render(<PrintButton id="second" />);
    fireEvent.click(screen.getByRole('button', { name: 'Print first' }));
    // No `afterprint` for the first print. The reader prints the second part.
    fireEvent.click(screen.getByRole('button', { name: 'Print second' }));
    expect(page.dataset.print).toBe('second');
    // Neither the first part's going nor a late `afterprint` of its print removes the second mark...
    first.unmount();
    expect(page.dataset.print).toBe('second');
    // ...and the `afterprint` that follows clears what is there, which is the second part's own.
    act(() => {
      window.dispatchEvent(new Event('afterprint'));
    });
    expect(page.dataset.print).toBeUndefined();
  });

  it('sets nothing until the button is used', () => {
    const view = render(<PrintButton id="part" />);
    expect(page.dataset.print).toBeUndefined();
    page.dataset.print = 'other';
    view.unmount();
    expect(page.dataset.print).toBe('other');
    expect(print).not.toHaveBeenCalled();
  });
});
