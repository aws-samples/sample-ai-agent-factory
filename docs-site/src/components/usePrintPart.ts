import { useCallback, useEffect } from 'react';

/**
 * Printing one part of a page.
 *
 * Returns the handler for a "Print" button. It names the part in `data-print` on the root element,
 * which the rules of `styles/print.css` read, asks the browser to print, and takes the mark off
 * when the browser says that the print is over.
 *
 * The mark does not outlive the component: were a browser to send no `afterprint`, a print of the
 * next page the reader opens would otherwise come out empty. Each side removes only its own mark,
 * so two parts on one page do not undo each other.
 *
 * @param id the id of the element to print, which is also the value of `data-print`
 */
export function usePrintPart(id: string): () => void {
  useEffect(
    () => () => {
      const page = document.documentElement;
      if (page.dataset.print === id) delete page.dataset.print;
    },
    [id],
  );

  return useCallback(() => {
    const page = document.documentElement;
    page.dataset.print = id;
    const done = () => {
      if (page.dataset.print === id) delete page.dataset.print;
    };
    window.addEventListener('afterprint', done, { once: true });
    window.print();
  }, [id]);
}
