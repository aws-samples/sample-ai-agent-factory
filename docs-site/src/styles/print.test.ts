import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import { BRIEF_SHEET_ID, SELF_CHECK_ID } from '../paths';

const DIR = dirname(fileURLToPath(import.meta.url));
const css = readFileSync(join(DIR, 'print.css'), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '');
const entry = readFileSync(join(DIR, '..', 'entry-client.tsx'), 'utf8');

/** The text before each block that opens at the top level of the stylesheet. */
function topLevelPreludes(text: string): string[] {
  const preludes: string[] = [];
  let depth = 0;
  let current = '';
  for (const char of text) {
    if (char === '{') {
      if (depth === 0) preludes.push(current.trim());
      depth += 1;
      current = '';
    } else if (char === '}') {
      depth -= 1;
      current = '';
    } else if (depth === 0) {
      current += char;
    }
  }
  expect(depth).toBe(0);
  return preludes;
}

describe('print stylesheet', () => {
  it('names the element that the Print button of the self-check marks', () => {
    // The button sets data-print to this id on the root element; the rule has to look for the same one.
    expect(css).toContain(`html[data-print='${SELF_CHECK_ID}']`);
    expect(css).toContain(`:not(:has(#${SELF_CHECK_ID}))`);
    expect(css).toContain(`:not(#${SELF_CHECK_ID})`);
    expect(css).toContain(`:not(#${SELF_CHECK_ID} *)`);
  });

  it('names the sheet that the Print button of the brief marks', () => {
    // The same three exclusions as for the self-check: what holds the sheet, the sheet, what is inside it.
    expect(css).toContain(`html[data-print='${BRIEF_SHEET_ID}']`);
    expect(css).toContain(`:not(:has(#${BRIEF_SHEET_ID}))`);
    expect(css).toContain(`:not(#${BRIEF_SHEET_ID})`);
    expect(css).toContain(`:not(#${BRIEF_SHEET_ID} *)`);
  });

  it('prints the brief as a sheet: a size for paper, the label beside its text, no link that paper cannot follow', () => {
    const rule = (selector: string): string => {
      const start = css.indexOf(`${selector} {`);
      expect(start, selector).toBeGreaterThan(-1);
      return css.slice(start, css.indexOf('}', start));
    };
    // The root carries the size, which the spacing of the sheet follows, and the text of the sheet takes it over.
    expect(rule(`html[data-print='${BRIEF_SHEET_ID}']`)).toMatch(/font-size:\s*10pt;/);
    expect(rule(`html[data-print='${BRIEF_SHEET_ID}'] #${BRIEF_SHEET_ID}`)).toMatch(/font-size:\s*1rem;/);
    // The attributes are the ones the component sets (Brief.test.tsx holds that side).
    const row = rule(`html[data-print='${BRIEF_SHEET_ID}'] #${BRIEF_SHEET_ID} [data-brief-row]`);
    expect(row).toMatch(/grid-template-columns:\s*[\d.]+rem minmax\(0, 1fr\);/);
    expect(row).toMatch(/break-inside:\s*avoid;/);
    expect(rule(`html[data-print='${BRIEF_SHEET_ID}'] #${BRIEF_SHEET_ID} [data-brief-rows]`)).toMatch(/gap:/);
    expect(rule(`html[data-print='${BRIEF_SHEET_ID}'] #${BRIEF_SHEET_ID} [data-screen-only]`)).toMatch(/display:\s*none\s*!important;/);
    // Plain paper, also where the browser prints backgrounds: neither the page nor the sheet keeps its own.
    expect(rule(`html[data-print='${BRIEF_SHEET_ID}'] body`)).toMatch(/background:\s*none;/);
    expect(rule(`html[data-print='${BRIEF_SHEET_ID}'] #${BRIEF_SHEET_ID}`)).toMatch(/background:\s*none;/);
  });

  it('has rules for the two parts that a Print button marks, and for nothing else', () => {
    const marks = new Set(Array.from(css.matchAll(/html\[data-print='([^']+)'\]/g), (match) => match[1]));
    expect([...marks].sort()).toEqual([BRIEF_SHEET_ID, SELF_CHECK_ID].sort());
  });

  it('changes nothing on a screen: every rule is for paper', () => {
    const preludes = topLevelPreludes(css);
    expect(preludes.length).toBeGreaterThan(0);
    for (const prelude of preludes) expect(prelude).toBe('@media print');
  });

  it('changes nothing in a print that no button asked for', () => {
    const selectors = css.match(/^ {2}[^{}@\n]+\{/gm) ?? [];
    expect(selectors.length).toBeGreaterThan(0);
    for (const selector of selectors) expect(selector.trim().startsWith('html[data-print=')).toBe(true);
  });

  it('carries no colour of its own', () => {
    expect(css).not.toMatch(/#[0-9a-f]{3,8}\b(?![^{]*\{)|\brgba?\(|(?<![\w-])white(?![\w-])/i);
  });

  it('is loaded by the client entry, after the tokens', () => {
    const tokens = entry.indexOf("import './styles/tokens.css';");
    const print = entry.indexOf("import './styles/print.css';");
    expect(tokens).toBeGreaterThan(-1);
    expect(print).toBeGreaterThan(tokens);
  });
});
