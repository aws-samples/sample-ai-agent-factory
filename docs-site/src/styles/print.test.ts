import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import { SELF_CHECK_ID } from '../paths';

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
