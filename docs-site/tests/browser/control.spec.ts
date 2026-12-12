/**
 * Browser gates for the ways to check a platform: the security controls by layer and the production
 * readiness self-check on the Security page, the governed path and the way from the three questions
 * to the self-check on the concept page, the two cost sections on the costs page, and what the
 * Agent Factory Portal is for on the Blueprint page.
 *
 * What a unit test cannot see is checked here: that a view is really shown or hidden by the
 * stylesheet and works before any script has run, that the ticks of the self-check are counted,
 * carried from one page to another and gone after a reload, that nothing is stored or sent, that
 * a print of the self-check leaves the rest of the page out, and that every new part stays inside
 * the window.
 */
import { expect, test, type Locator, type Page } from '@playwright/test';
import { SITE_NAME, escapeRegExp, href, sweepRoutes } from './routes';

const HOME = '/';
const SECURITY = '/reference/security/';
const CONCEPT = '/concepts/agent-factory/';
const COSTS = '/start/costs-and-cleanup/';
const BLUEPRINT = '/projects/blueprint/';
const SUPPORT_ENVELOPE = '/reference/support-envelope/';
const CAPABILITY_CONTRACTS = '/concepts/capability-contracts/';

const REFLOW_WIDTHS = [320, 390, 768, 1100, 1440];
const STEP_IDS = ['register', 'approve', 'authorize', 'screen', 'trace', 'evaluate', 'attribute', 'contain'];
const SELF_CHECK_TITLE = 'Check yourself: production readiness';

async function overflow(page: Page) {
  return page.evaluate(() => Math.max(document.documentElement.scrollWidth, document.body.scrollWidth) - window.innerWidth);
}

async function expectNoOverflowAt(page: Page, widths: readonly number[], what: string) {
  const height = page.viewportSize()?.height ?? 900;
  for (const width of widths) {
    await page.setViewportSize({ width, height });
    await page.waitForFunction((expected) => window.innerWidth === expected, width);
    expect(await overflow(page), `${what} at ${width}px`).toBeLessThanOrEqual(0);
  }
}

/** True when the element named by the URL's fragment is in the window. */
async function landedOn(page: Page, route: string, id: string) {
  await expect(page).toHaveURL(new RegExp(`${escapeRegExp(href(route))}#${escapeRegExp(id)}$`));
  await expect(page.locator(`[id="${id}"]`)).toBeInViewport();
}

function selfCheck(page: Page): Locator {
  return page.locator('#self-check');
}

function box(page: Page, statement: string): Locator {
  return selfCheck(page).locator(`input[data-statement="${statement}"]`);
}

function score(page: Page): Locator {
  return selfCheck(page).locator('[data-score]');
}

function bar(page: Page, question: string): Locator {
  return selfCheck(page).locator(`[data-self-check-result] li[data-question="${question}"]`);
}

test.describe('security controls, by project or by layer', () => {
  test('shows the table first, and the five layers when their option is chosen', async ({ page }) => {
    await page.goto(href(SECURITY));
    const views = page.locator('[data-security-views]');
    const byProject = views.locator('[data-view="project"]');
    const byLayer = views.locator('[data-view="layer"]');
    await expect(views.getByRole('radio', { name: 'By project' })).toBeChecked();
    await expect(byProject).toBeVisible();
    await expect(byLayer).toBeHidden();

    await views.locator('label[for="security-view-layer"]').click();
    await expect(views.getByRole('radio', { name: 'By layer' })).toBeChecked();
    await expect(byLayer).toBeVisible();
    await expect(byProject).toBeHidden();
    await expect(byLayer.locator('[data-layer]')).toHaveCount(5);
    for (const layer of await byLayer.locator('[data-layer]').all()) {
      await expect(layer.getByRole('heading', { level: 3 })).toBeVisible();
      await expect(layer.locator('[data-stays-with-you]')).toBeVisible();
    }
    expect(await overflow(page), 'the layer view must not make the page wider than the window').toBeLessThanOrEqual(0);

    await views.locator('label[for="security-view-project"]').click();
    await expect(byProject).toBeVisible();
    await expect(byLayer).toBeHidden();
  });

  test('can be worked from the keyboard, and shows where the focus is', async ({ page }) => {
    await page.goto(href(SECURITY));
    const views = page.locator('[data-security-views]');
    const project = views.getByRole('radio', { name: 'By project' });
    const layer = views.getByRole('radio', { name: 'By layer' });
    await project.focus();
    await page.keyboard.press('ArrowRight');
    await expect(layer).toBeChecked();
    await expect(layer).toBeFocused();
    await expect(views.locator('[data-view="layer"]')).toBeVisible();
    // The option itself is hidden from sight, so its label carries the focus ring.
    const ring = await views.locator('label[for="security-view-layer"]').evaluate((label) => {
      const style = getComputedStyle(label);
      return { style: style.outlineStyle, width: Number.parseFloat(style.outlineWidth) };
    });
    expect(ring.style).not.toBe('none');
    expect(ring.width).toBeGreaterThanOrEqual(2);
    await page.keyboard.press('ArrowLeft');
    await expect(project).toBeChecked();
    await expect(views.locator('[data-view="project"]')).toBeVisible();
  });

  test('counts above the layers what the layers below show', async ({ page }) => {
    await page.goto(href(SECURITY));
    await page.locator('label[for="security-view-layer"]').click();
    const byLayer = page.locator('[data-security-views] [data-view="layer"]');
    await expect(byLayer).toBeVisible();
    const tally = async (key: string) => Number((await byLayer.locator(`[data-tally="${key}"]`).innerText()).trim());

    const postures = await byLayer
      .locator('[data-control] li[data-project]')
      .evaluateAll((cells) => cells.map((cell) => (cell as HTMLElement).dataset.posture ?? ''));
    // Six rows of the security matrix, one cell for each of the four projects.
    expect(postures).toHaveLength(24);
    const covered = postures.filter((posture) => posture !== 'not-applicable' && posture !== 'outside-envelope');
    expect(await tally('controls')).toBe(covered.length);
    expect(await tally('not-covered')).toBe(postures.length - covered.length);
    for (const posture of new Set(covered)) {
      expect(await tally(posture), posture).toBe(covered.filter((entry) => entry === posture).length);
    }
    expect(await tally('limitations')).toBe(await byLayer.locator('[data-stays-with-you] a').count());

    // Every cell says its posture in words, with an icon: colour is never the only cue.
    for (const badge of await byLayer.locator('[data-control] li[data-project] [data-posture]').all()) {
      await expect(badge.locator('svg')).toBeAttached();
      expect((await badge.innerText()).trim().length).toBeGreaterThan(0);
    }
  });

  test('keeps the layers inside the window at every reflow width', async ({ page }) => {
    await page.goto(href(SECURITY));
    await page.locator('label[for="security-view-layer"]').click();
    await expect(page.locator('[data-security-views] [data-view="layer"]')).toBeVisible();
    await expectNoOverflowAt(page, REFLOW_WIDTHS, 'the layer view');
  });

  test('leads from a limitation that stays with the reader to its card on the support envelope page', async ({ page }) => {
    await page.goto(href(SECURITY));
    await page.locator('label[for="security-view-layer"]').click();
    const link = page.locator('[data-security-views] [data-view="layer"] [data-stays-with-you] a').first();
    const target = ((await link.getAttribute('href')) ?? '').split('#')[1];
    expect(target.length).toBeGreaterThan(0);
    await link.click();
    await landedOn(page, SUPPORT_ENVELOPE, target);
  });
});

test.describe('a page with a switch, loaded again', () => {
  for (const { route, name, other } of [
    { route: SECURITY, name: 'security-view', other: 'layer' },
    { route: HOME, name: 'capability-view', other: 'route' },
  ]) {
    test(`${route} opens on its first view, where links from other pages land`, async ({ page }) => {
      await page.goto(href(route));
      const views = page.locator('[data-view-switch]', { has: page.locator(`input[name="${name}"]`) });
      await views.locator(`label[for="${name}-${other}"]`).click();
      await expect(views.locator(`[data-view="${other}"]`)).toBeVisible();
      await page.reload();
      // Firefox brings back the state of a form control after a reload unless the control has
      // autocomplete off (measured with Firefox 155). The unit test of the switch pins the attribute;
      // this checks the outcome in the browser the gates run in.
      await expect(views.locator(`input[name="${name}"]`).first()).toBeChecked();
      await expect(views.locator('[data-view="project"]')).toBeVisible();
      await expect(views.locator(`[data-view="${other}"]`)).toBeHidden();
    });

    test(`${route} keeps nothing a link could land on in a view that is not shown at first`, async ({ page }) => {
      await page.goto(href(route));
      const ids = await page
        .locator('[data-view-switch] > [data-view]:not([data-index="0"]) [id]')
        .evaluateAll((elements) => elements.map((element) => element.id));
      expect(ids).toEqual([]);
    });
  }
});

test.describe('the production readiness self-check', () => {
  test('is where its link lands, with fifteen open statements', async ({ page }) => {
    await page.goto(`${href(SECURITY)}#self-check`);
    const check = selfCheck(page);
    await expect(check).toBeInViewport();
    await expect(check.getByRole('heading', { level: 3, name: SELF_CHECK_TITLE })).toBeVisible();
    await expect(check.locator('input[type="checkbox"]')).toHaveCount(15);
    await expect(check.locator('input[type="checkbox"]:checked')).toHaveCount(0);
    for (const question of ['readiness', 'cost', 'governance']) {
      await expect(check.locator(`fieldset[data-question="${question}"] input[type="checkbox"]`)).toHaveCount(5);
      await expect(bar(page, question)).toContainText('0 of 5');
    }
    await expect(score(page)).toHaveText('0 of 15');
    await expect(check.getByRole('button', { name: 'Clear ticks' })).toBeDisabled();
    // Its section is "Before production use", after the checklist.
    await expect(page.locator('section#before-production #self-check')).toHaveCount(1);
  });

  test('counts the ticks, fills the bars and says what to take on next', async ({ page }) => {
    await page.goto(href(SECURITY));
    const check = selfCheck(page);
    await box(page, 'readiness-pipeline').check();
    // The statement is the label of its box.
    await check.locator('label[for="check-governance-policy"]').click();
    await box(page, 'governance-audit').check();
    await expect(box(page, 'governance-policy')).toBeChecked();

    await expect(score(page)).toHaveText('3 of 15');
    await expect(bar(page, 'readiness')).toContainText('1 of 5');
    await expect(bar(page, 'cost')).toContainText('0 of 5');
    await expect(bar(page, 'governance')).toContainText('2 of 5');
    await expect(bar(page, 'governance').locator('[data-pips] [data-on]')).toHaveCount(2);
    await expect(bar(page, 'cost').locator('[data-pips] [data-on]')).toHaveCount(0);

    // Three open statements, one of each group in turn, and none that is ticked.
    const next = check.locator('[data-self-check-next] ol > li');
    await expect(next).toHaveCount(3);
    for (const statement of ['readiness-pipeline', 'governance-policy', 'governance-audit']) {
      const text = (await check.locator(`label[for="check-${statement}"]`).innerText()).trim();
      await expect(check.locator('[data-self-check-next]')).not.toContainText(text);
    }
    const firstOpen = (await check.locator('label[for="check-readiness-evaluation"]').innerText()).trim();
    await expect(next.first()).toContainText(firstOpen);

    const clear = check.getByRole('button', { name: 'Clear ticks' });
    await expect(clear).toBeEnabled();
    await clear.click();
    await expect(score(page)).toHaveText('0 of 15');
    await expect(check.locator('input[type="checkbox"]:checked')).toHaveCount(0);
    await expect(clear).toBeDisabled();
    expect(await overflow(page)).toBeLessThanOrEqual(0);
  });

  test('says that nothing is left once every statement is ticked', async ({ page }) => {
    await page.goto(href(SECURITY));
    const check = selfCheck(page);
    for (const input of await check.locator('input[type="checkbox"]').all()) await input.check();
    await expect(score(page)).toHaveText('15 of 15');
    await expect(check.locator('[data-self-check-next] ol')).toHaveCount(0);
    await expect(check.locator('[data-self-check-next]')).toContainText('Every statement is ticked.');
    await expect(check.locator('[data-self-check-result] [data-pips] [data-on]')).toHaveCount(15);
  });

  test('can be ticked from the keyboard, and shows where the focus is', async ({ page }) => {
    await page.goto(href(SECURITY));
    const first = box(page, 'readiness-pipeline');
    await first.focus();
    await page.keyboard.press('Space');
    await expect(first).toBeChecked();
    await expect(score(page)).toHaveText('1 of 15');
    const ring = await first.evaluate((input) => {
      const style = getComputedStyle(input);
      return { style: style.outlineStyle, width: Number.parseFloat(style.outlineWidth) };
    });
    expect(ring.style).not.toBe('none');
    expect(ring.width).toBeGreaterThanOrEqual(2);
    // The next stop is the next box: the links under a statement come after it, in reading order.
    await page.keyboard.press('Space');
    await expect(first).not.toBeChecked();
    // A box is large enough to hit with a finger.
    const size = await first.boundingBox();
    expect(size?.width ?? 0).toBeGreaterThanOrEqual(24);
    expect(size?.height ?? 0).toBeGreaterThanOrEqual(24);
  });

  test('forgets the ticks when the page is loaded again', async ({ page }) => {
    await page.goto(`${href(SECURITY)}#self-check`);
    await box(page, 'cost-budget').check();
    await box(page, 'governance-guardrail').check();
    await expect(score(page)).toHaveText('2 of 15');
    await page.reload();
    await expect(selfCheck(page).locator('input[type="checkbox"]')).toHaveCount(15);
    await expect(score(page)).toHaveText('0 of 15');
    // Also after the script has taken the page over: nothing brings a tick back. In Firefox that takes
    // the form's autocomplete off (measured with Firefox 155), which the unit test of the self-check pins.
    await expect(selfCheck(page).getByRole('button', { name: 'Clear ticks' })).toBeDisabled();
    await expect(selfCheck(page).locator('input[type="checkbox"]:checked')).toHaveCount(0);
  });

  test('stores nothing and sends nothing', async ({ page, context }) => {
    await page.addInitScript(() => {
      // A clipboard that takes the text, so the copy is part of what is watched here.
      Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: () => Promise.resolve() } });
    });
    await page.goto(href(SECURITY));
    await page.waitForLoadState('networkidle');
    const requests: string[] = [];
    page.on('request', (request) => requests.push(`${request.method()} ${request.url()}`));

    const check = selfCheck(page);
    for (const statement of ['readiness-pipeline', 'cost-attribution', 'governance-central-read']) {
      await box(page, statement).check();
    }
    await expect(score(page)).toHaveText('3 of 15');
    await check.getByRole('button', { name: 'Copy summary' }).click();
    await expect(check.getByRole('button', { name: 'Copied' })).toBeVisible();
    await check.getByRole('button', { name: 'Clear ticks' }).click();
    await box(page, 'cost-estimate').check();
    await expect(score(page)).toHaveText('1 of 15');

    expect(requests, 'requests made while the self-check was used').toEqual([]);
    expect(await context.cookies()).toEqual([]);
    const stored = await page.evaluate(() => ({ local: window.localStorage.length, session: window.sessionStorage.length }));
    expect(stored).toEqual({ local: 0, session: 0 });
  });

  test('takes over a box that was ticked before the script ran', async ({ page }) => {
    let release: () => void = () => undefined;
    const held = new Promise<void>((resolve) => {
      release = resolve;
    });
    await page.route(/\/assets\/[^?#]*\.js(?:[?#].*)?$/, async (route) => {
      await held;
      await route.continue();
    });
    // The page is there before its script: "commit" does not wait for the script that is held back.
    await page.goto(href(SECURITY), { waitUntil: 'commit' });
    const early = box(page, 'cost-budget');
    await early.waitFor();
    await early.check();
    await expect(early).toBeChecked();
    // Still the prerendered page: nothing has counted the tick yet.
    await expect(score(page)).toHaveText('0 of 15');

    release();
    await expect(score(page)).toHaveText('1 of 15');
    await expect(early).toBeChecked();
    await expect(bar(page, 'cost')).toContainText('1 of 5');
    await expect(selfCheck(page).getByRole('button', { name: 'Clear ticks' })).toBeEnabled();
  });

  test('copies the summary of what the page shows', async ({ page, context }) => {
    await context.grantPermissions(['clipboard-read', 'clipboard-write']);
    await page.goto(href(SECURITY));
    await page.bringToFront();
    const check = selfCheck(page);
    await box(page, 'readiness-pipeline').check();
    await box(page, 'cost-gateway').check();
    await check.getByRole('button', { name: 'Copy summary' }).click();
    await expect(check.getByRole('button', { name: 'Copied' })).toBeVisible();
    await expect(check.locator('[data-self-check-manual]')).toHaveCount(0);

    const copied = await page.evaluate(() => navigator.clipboard.readText());
    const lines = copied.split('\n');
    expect(lines[0]).toBe(`Production readiness self-check (${SITE_NAME})`);
    expect(lines[1]).toBe('True today: 2 of 15');
    expect(lines[2]).toBe('Production readiness 1 of 5 | Cost 1 of 5 | Governance 0 of 5');
    // Thirteen statements are open, and each is listed with where the repository shows it.
    expect(lines.filter((line) => line.startsWith('- ['))).toHaveLength(13);
    expect(copied).not.toMatch(/https?:/);
    // The button says so for a moment and then offers the copy again.
    await expect(check.getByRole('button', { name: 'Copy summary' })).toBeVisible();
  });

  test('shows the summary to copy by hand where the clipboard is refused', async ({ page }) => {
    await page.addInitScript(() => {
      Object.defineProperty(navigator, 'clipboard', {
        configurable: true,
        value: { writeText: () => Promise.reject(new Error('refused')) },
      });
    });
    await page.goto(href(SECURITY));
    const check = selfCheck(page);
    await box(page, 'governance-approval').check();
    await check.getByRole('button', { name: 'Copy summary' }).click();
    const manual = check.locator('[data-self-check-manual] textarea');
    await expect(manual).toBeVisible();
    await expect(manual).toHaveValue(/True today: 1 of 15/);
    await expect(check.getByLabel('Copying is not available in this browser.', { exact: false })).toBeVisible();
    const selection = await manual.evaluate((area) => {
      const text = area as HTMLTextAreaElement;
      return { start: text.selectionStart, end: text.selectionEnd, length: text.value.length, readOnly: text.readOnly };
    });
    expect(selection.readOnly).toBe(true);
    expect(selection.start).toBe(0);
    expect(selection.end).toBe(selection.length);
    expect(await overflow(page)).toBeLessThanOrEqual(0);
  });

  test('prints the self-check alone', async ({ page }) => {
    await page.addInitScript(() => {
      const counter = window as unknown as { printed?: number };
      window.print = () => {
        counter.printed = (counter.printed ?? 0) + 1;
      };
    });
    await page.goto(href(SECURITY));
    const check = selfCheck(page);
    await box(page, 'readiness-registry').check();
    await check.getByRole('button', { name: 'Print' }).click();
    expect(await page.evaluate(() => (window as unknown as { printed?: number }).printed)).toBe(1);
    await expect(page.locator('html')).toHaveAttribute('data-print', 'self-check');

    await page.emulateMedia({ media: 'print' });
    await expect(check).toBeVisible();
    await expect(score(page)).toHaveText('1 of 15');
    await expect(score(page)).toBeVisible();
    await expect(check.locator('fieldset[data-question]').first()).toBeVisible();
    // The paper carries the list and the result, without the page around them and without the buttons.
    await expect(page.locator('h1')).toBeHidden();
    await expect(page.locator('[data-security-views]')).toBeHidden();
    await expect(page.getByRole('contentinfo')).toBeHidden();
    await expect(check.locator('[data-self-check-actions]')).toBeHidden();
    const strays = await page.evaluate(() => {
      const kept = document.getElementById('self-check') as HTMLElement;
      return Array.from(document.body.querySelectorAll<HTMLElement>('*'))
        .filter((element) => element !== kept && !kept.contains(element) && !element.contains(kept))
        .filter((element) => element.getClientRects().length > 0)
        .map((element) => `${element.tagName.toLowerCase()}.${element.className}`);
    });
    expect(strays, 'elements outside the self-check that would be printed').toEqual([]);

    // After the print the mark is gone, and a print from the browser's menu prints the whole page again.
    await page.evaluate(() => window.dispatchEvent(new Event('afterprint')));
    await expect(page.locator('html')).not.toHaveAttribute('data-print', 'self-check');
    await expect(page.locator('h1')).toBeVisible();
    await page.emulateMedia({ media: 'screen' });
    await expect(check.locator('[data-self-check-actions]')).toBeVisible();
  });

  test('stays inside the window at every reflow width, with ticks and with the summary shown', async ({ page }) => {
    await page.addInitScript(() => {
      Object.defineProperty(navigator, 'clipboard', {
        configurable: true,
        value: { writeText: () => Promise.reject(new Error('refused')) },
      });
    });
    await page.goto(href(SECURITY));
    const check = selfCheck(page);
    await box(page, 'readiness-stop').check();
    await check.getByRole('button', { name: 'Copy summary' }).click();
    await expect(check.locator('[data-self-check-manual] textarea')).toBeVisible();
    await expectNoOverflowAt(page, REFLOW_WIDTHS, 'the self-check');
  });
});

test.describe('what stands behind a statement of the self-check', () => {
  test('is one click away: a part of the same page, or a part of another page', async ({ page }) => {
    await page.goto(href(SECURITY));
    const item = (statement: string) => selfCheck(page).locator('li', { has: page.locator(`input[data-statement="${statement}"]`) });

    // The security controls are further up on the same page.
    await item('governance-guardrail').locator('a[href="#controls"]').click();
    await landedOn(page, SECURITY, 'controls');

    await page.goto(href(SECURITY));
    await item('readiness-registry').locator('a[href$="#matrix-registry"]').click();
    await landedOn(page, CAPABILITY_CONTRACTS, 'matrix-registry');

    await page.goto(href(SECURITY));
    await item('governance-central-read').locator('a[href$="#agent-factory-portal"]').click();
    await landedOn(page, BLUEPRINT, 'agent-factory-portal');

    await page.goto(href(SECURITY));
    await item('cost-estimate').locator(`a[href="${href(COSTS)}"]`).click();
    await expect(page).toHaveURL(new RegExp(`${escapeRegExp(href(COSTS))}$`));
    await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
  });
});

test.describe('from the three questions to the self-check and back', () => {
  test('shows no count on a page that was just loaded, and leads to the self-check', async ({ page }) => {
    await page.goto(href(CONCEPT));
    await expect(page.locator('#platform-first [data-question]')).toHaveCount(3);
    await expect(page.locator('[data-question-score]')).toHaveCount(0);
    await page.locator('#platform-first').getByRole('link', { name: SELF_CHECK_TITLE }).click();
    await landedOn(page, SECURITY, 'self-check');
    await expect(score(page)).toHaveText('0 of 15');
  });

  test('carries the ticks to the concept page and back, within one visit', async ({ page }) => {
    await page.goto(href(SECURITY));
    for (const statement of ['governance-policy', 'governance-audit', 'cost-budget']) await box(page, statement).check();
    await expect(score(page)).toHaveText('3 of 15');

    // A link of the site, so the page is not loaded again: what stands behind the first governance statement.
    const item = selfCheck(page).locator('li', { has: page.locator('input[data-statement="governance-policy"]') });
    await item.locator('a[href$="#question-governance"]').click();
    await landedOn(page, CONCEPT, 'question-governance');

    const count = (question: string) => page.locator(`[data-question-score="${question}"]`);
    await expect(count('governance')).toContainText('Your self-check: 2 of 5');
    await expect(count('cost')).toContainText('Your self-check: 1 of 5');
    await expect(count('readiness')).toContainText('Your self-check: 0 of 5');
    await expect(count('governance').locator('[data-pips] [data-on]')).toHaveCount(2);
    expect(await overflow(page)).toBeLessThanOrEqual(0);

    await count('governance').getByRole('link', { name: 'Your self-check' }).click();
    await landedOn(page, SECURITY, 'self-check');
    await expect(score(page)).toHaveText('3 of 15');
    for (const statement of ['governance-policy', 'governance-audit', 'cost-budget']) await expect(box(page, statement)).toBeChecked();
  });

  test('leads from the notice on Home to the self-check', async ({ page }) => {
    await page.goto(href(HOME));
    await page.getByRole('note', { name: 'Real resources, real costs' }).getByRole('link', { name: 'Production readiness self-check' }).click();
    await landedOn(page, SECURITY, 'self-check');
  });
});

test.describe('how an agent is governed and observed', () => {
  test('shows eight steps in order, each with the projects that show it and where to compare them', async ({ page }) => {
    await page.goto(href(CONCEPT));
    const section = page.locator('section#governed');
    await expect(section.getByRole('heading', { level: 2 })).toHaveText('How an agent is governed and observed');
    // The last section on the platform. Only the brief, which sums the page up, comes after it.
    const order = await page.evaluate(() => Array.from(document.querySelectorAll('main section[id]'), (element) => element.id));
    expect(order.slice(-2)).toEqual(['governed', 'brief']);

    const steps = section.locator('[data-govern-path] > [data-step]');
    await expect(steps).toHaveCount(STEP_IDS.length);
    expect(await steps.evaluateAll((cards) => cards.map((card) => (card as HTMLElement).dataset.step))).toEqual(STEP_IDS);
    for (const step of await steps.all()) {
      await step.scrollIntoViewIfNeeded();
      await expect(step.getByRole('heading', { level: 3 })).toBeVisible();
      expect(await step.locator('li[data-project]').count()).toBeGreaterThan(0);
      expect(await step.locator('a[href*="#matrix-"], a[href*="#question-"]').count()).toBeGreaterThan(0);
    }
    // A posture is an icon and a label wherever it is shown.
    for (const badge of await section.locator('li[data-project] [data-posture]').all()) {
      await expect(badge.locator('svg')).toBeAttached();
      expect((await badge.innerText()).trim().length).toBeGreaterThan(0);
    }
  });

  test('leads from a step to the row of the security controls, to a row of the capability matrix and to a question', async ({
    page,
  }) => {
    await page.goto(href(CONCEPT));
    await page.locator('[data-step="screen"] a[href$="#matrix-guardrails"]').click();
    await landedOn(page, SECURITY, 'matrix-guardrails');
    // The row is in the view the page opens on.
    await expect(page.locator('[data-security-views] [data-view="project"]')).toBeVisible();

    await page.goto(href(CONCEPT));
    await page.locator('[data-step="register"] a[href$="#matrix-registry"]').click();
    await landedOn(page, CAPABILITY_CONTRACTS, 'matrix-registry');

    // A question is on the page the path is on: the link is inside the page and the browser scrolls to it.
    await page.goto(href(CONCEPT));
    await page.locator('[data-step="contain"] a[href="#question-readiness"]').click();
    await landedOn(page, CONCEPT, 'question-readiness');
  });

  test('keeps the steps inside the window at every reflow width', async ({ page }) => {
    await page.goto(href(CONCEPT));
    await page.locator('section#governed').scrollIntoViewIfNeeded();
    await expectNoOverflowAt(page, REFLOW_WIDTHS, 'the governed path');
  });
});

test.describe('where cost sits and the cost controls', () => {
  test('stand before the sections by project, each a jump away', async ({ page }) => {
    await page.goto(href(COSTS));
    const order = await page.evaluate(() => Array.from(document.querySelectorAll('main section[id]'), (element) => element.id));
    expect(order.slice(0, 2)).toEqual(['where-cost-sits', 'cost-controls']);
    expect(order).toHaveLength(6);

    const jump = page.getByRole('navigation', { name: 'On this page' });
    await jump.getByRole('link', { name: 'Cost controls' }).click();
    await landedOn(page, COSTS, 'cost-controls');
    await jump.getByRole('link', { name: 'Where cost sits' }).click();
    await landedOn(page, COSTS, 'where-cost-sits');
  });

  test('show the two layers and one card for each project, with no figure', async ({ page }) => {
    await page.goto(href(COSTS));
    const layers = page.locator('#where-cost-sits [data-cost-layer]');
    await expect(layers).toHaveCount(2);
    for (const layer of await layers.all()) {
      await expect(layer.getByRole('heading', { level: 3 })).toBeVisible();
      expect(await layer.locator('ul > li').count()).toBeGreaterThanOrEqual(6);
      await expect(layer.locator('[data-sources] a')).toHaveCount(1);
    }
    const controls = page.locator('#cost-controls li[data-cost-control]');
    await expect(controls).toHaveCount(4);
    expect(await controls.evaluateAll((cards) => cards.map((card) => (card as HTMLElement).dataset.costControl))).toEqual([
      'workshop',
      'self-service',
      'mcp-gateway',
      'blueprint',
    ]);
    for (const control of await controls.all()) {
      const badge = control.locator('span[data-posture]');
      await expect(badge.locator('svg')).toBeAttached();
      expect((await badge.innerText()).trim().length).toBeGreaterThan(0);
    }
    // Where cost sits and what exists for it, never what it comes to.
    for (const id of ['where-cost-sits', 'cost-controls']) {
      expect(await page.locator(`section#${id}`).innerText(), id).not.toMatch(/[$€£]|\bUSD\b/);
    }
  });

  test('lead to the Cost row, to the limit of the billed cost view and to a teardown', async ({ page }) => {
    await page.goto(href(COSTS));
    await page.locator('#cost-controls [data-cost-note="teardown"] a[href="#blueprint"]').click();
    await landedOn(page, COSTS, 'blueprint');

    await page.goto(href(COSTS));
    await page.locator('#cost-controls [data-cost-note="billed-cost"] a[href*="/reference/support-envelope/#"]').click();
    await landedOn(page, SUPPORT_ENVELOPE, 'blueprint-portal-billed-cost');

    await page.goto(href(COSTS));
    await page.locator('#cost-controls [data-cost-note="billed-cost"] a[href$="#agent-factory-portal"]').click();
    await landedOn(page, BLUEPRINT, 'agent-factory-portal');

    await page.goto(href(COSTS));
    await page.locator('#cost-controls a[href$="#matrix-cost"]').click();
    await landedOn(page, CAPABILITY_CONTRACTS, 'matrix-cost');
  });

  test('stay inside the window at every reflow width', async ({ page }) => {
    await page.goto(href(COSTS));
    await expectNoOverflowAt(page, REFLOW_WIDTHS, 'the costs page');
  });
});

test.describe('what the Agent Factory Portal is for', () => {
  test('says it before the envelope: three rules, seven roles and three drawn views', async ({ page }) => {
    await page.goto(href(BLUEPRINT));
    const section = page.locator('section#agent-factory-portal');
    await expect(section.getByRole('heading', { level: 2 })).toHaveText('Agent Factory Portal (opt-in)');
    await expect(section.locator('[data-portal-rules-first] > [data-rule]')).toHaveCount(3);
    await expect(section.locator('[data-portal-roles] > [data-role]')).toHaveCount(7);
    await expect(section.locator('[data-portal-views] > figure[data-portal-view]')).toHaveCount(3);
    expect(await section.locator('h3').allInnerTexts()).toEqual([
      'Why reading everything changes nothing',
      'What each role reads and may decide',
      'Three views, as the guide describes them',
      'What was validated',
      'Rules it keeps',
      'Not validated live',
      'Read the guide and the evidence',
    ]);
    // The envelope follows what the portal is for.
    const follows = await section.evaluate((element) => {
      const views = element.querySelector('[data-portal-views]') as HTMLElement;
      const table = element.querySelector('table') as HTMLElement;
      return (views.compareDocumentPosition(table) & Node.DOCUMENT_POSITION_FOLLOWING) !== 0;
    });
    expect(follows).toBe(true);
  });

  test('draws the views as illustrations that cannot be pressed', async ({ page }) => {
    await page.goto(href(BLUEPRINT));
    const figures = page.locator('[data-portal-views] > figure[data-portal-view]');
    for (const figure of await figures.all()) {
      await figure.scrollIntoViewIfNeeded();
      await expect(figure.locator('figcaption')).toContainText('Illustration.');
      // The frame is the first child of the figure: nothing in it takes the focus or a click.
      const pressable = await figure.evaluate(
        (element) => (element.firstElementChild as HTMLElement).querySelectorAll('a, button, input, select, textarea, [tabindex], [role]').length,
      );
      expect(pressable).toBe(0);
      expect(await figure.locator('img, picture, video, canvas').count()).toBe(0);
    }
    await expect(page.locator('section#agent-factory-portal')).toContainText('is not a picture of a running portal');
  });

  test('stays inside the window at every reflow width', async ({ page }) => {
    await page.goto(href(BLUEPRINT));
    await page.locator('[data-portal-roles]').scrollIntoViewIfNeeded();
    await expectNoOverflowAt(page, REFLOW_WIDTHS, 'the Blueprint page');
  });
});

test.describe('before any script has run', () => {
  test.use({ javaScriptEnabled: false });

  test('the security controls switch to the layers and back', async ({ page }) => {
    await page.goto(href(SECURITY));
    const views = page.locator('[data-security-views]');
    await expect(views.locator('[data-view="project"]')).toBeVisible();
    await expect(views.locator('[data-view="layer"]')).toBeHidden();
    await views.locator('label[for="security-view-layer"]').click();
    await expect(views.locator('[data-view="layer"]')).toBeVisible();
    await expect(views.locator('[data-view="project"]')).toBeHidden();
    await expect(views.locator('[data-view="layer"] [data-layer]')).toHaveCount(5);
    await expect(views.locator('[data-view="layer"] [data-layer-tally]')).toBeVisible();
    await views.locator('label[for="security-view-project"]').click();
    await expect(views.locator('[data-view="project"]')).toBeVisible();
  });

  test('the self-check is a list that can be ticked, and says why it shows no score', async ({ page }) => {
    await page.goto(href(SECURITY));
    const check = selfCheck(page);
    await expect(check.locator('input[type="checkbox"]')).toHaveCount(15);
    await box(page, 'readiness-pipeline').check();
    await expect(box(page, 'readiness-pipeline')).toBeChecked();
    // Nothing counts the tick here, so no score is shown beside it.
    await expect(check.locator('[data-self-check-no-script]')).toBeVisible();
    await expect(check.locator('[data-self-check-no-script]')).toContainText('Counting the ticks takes JavaScript');
    await expect(check.locator('[data-self-check-result]')).toBeHidden();
    await expect(check.getByRole('button')).toHaveCount(0);
  });

  test('the governed path, the cost sections and the portal overview are in the page', async ({ page }) => {
    await page.goto(href(CONCEPT));
    await expect(page.locator('#governed [data-govern-path] > [data-step]')).toHaveCount(STEP_IDS.length);
    await expect(page.locator('#platform-first').getByRole('link', { name: SELF_CHECK_TITLE })).toBeVisible();
    await expect(page.locator('[data-question-score]')).toHaveCount(0);

    await page.goto(href(COSTS));
    await expect(page.locator('#where-cost-sits [data-cost-layer]')).toHaveCount(2);
    await expect(page.locator('#cost-controls li[data-cost-control]')).toHaveCount(4);

    await page.goto(href(BLUEPRINT));
    await expect(page.locator('[data-portal-rules-first] > [data-rule]')).toHaveCount(3);
    await expect(page.locator('[data-portal-roles] > [data-role]')).toHaveCount(7);
    await expect(page.locator('[data-portal-views] > figure[data-portal-view]')).toHaveCount(3);
  });
});

/* ------------------------------------------------------------------ links to a part of the same page */

const { routes } = sweepRoutes();

test.describe('a link to a part of the page it is on', () => {
  test('is a plain link inside the page, which the browser scrolls to', async ({ request }, testInfo) => {
    test.skip(testInfo.project.name !== 'desktop', 'the prerendered pages are the same in every project');
    test.setTimeout(180_000);
    const routed: string[] = [];
    let inPage = 0;

    for (const route of routes) {
      const response = await request.get(href(route));
      expect(response.ok(), `${route} is served`).toBe(true);
      const html = await response.text();
      for (const match of html.matchAll(/<a\b[^>]*\bhref="([^"]*#[^"]*)"/g)) {
        const [path] = match[1].replace(/&amp;/g, '&').split('#');
        if (path === '') inPage += 1;
        // The site scrolls to a fragment after a move to another page, and the browser does it for a link
        // inside a page. A link that names the path of the page it is on gets neither: the address changes
        // and the page stays where it is.
        else if (path === href(route)) routed.push(`${route}: ${match[1]}`);
      }
    }

    expect(inPage, 'links inside a page were found').toBeGreaterThan(20);
    expect(routed).toEqual([]);
  });
});
