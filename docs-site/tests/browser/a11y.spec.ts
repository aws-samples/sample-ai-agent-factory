/**
 * Accessibility sweep: every URL in dist/sitemap.xml, at both viewports.
 *
 * Each page must render exactly one h1 and one main#main-content before axe runs,
 * so a blank page can never pass. axe runs with WCAG 2.0/2.1/2.2 A and AA plus
 * best-practice rules, colour contrast enabled (the default). Any violation fails.
 */
import AxeBuilder from '@axe-core/playwright';
import { expect, test, type Page, type TestInfo } from '@playwright/test';
import { KNOWN_ROUTES, SITE_NAME, href, sweepRoutes } from './routes';

type Violations = Awaited<ReturnType<AxeBuilder['analyze']>>['violations'];

const AXE_TAGS = ['wcag2a', 'wcag2aa', 'wcag21aa', 'wcag22aa', 'best-practice'];

const { routes, sitemap } = sweepRoutes();

/**
 * Let time-based entrance animations finish before auditing, so axe measures the
 * settled page rather than a frame of the hero mid-fade. Scroll-driven animations
 * (which never "finish") and the canvas background are left alone; the reveal
 * moves without fading, so it cannot affect contrast in any state.
 */
async function settleAnimations(page: Page) {
  await page.evaluate(() =>
    Promise.race([
      Promise.all(
        document
          .getAnimations()
          .filter((animation) => animation.timeline instanceof DocumentTimeline)
          .map((animation) => animation.finished.catch(() => undefined)),
      ),
      new Promise((resolve) => setTimeout(resolve, 2_000)),
    ]),
  );
}

function summarise(violations: Violations) {
  return violations.map((violation) => ({
    id: violation.id,
    impact: violation.impact,
    help: violation.help,
    helpUrl: violation.helpUrl,
    nodes: violation.nodes.map((node) => ({
      target: node.target,
      html: node.html.slice(0, 300),
      failureSummary: node.failureSummary,
      // For colour contrast this carries fgColor, bgColor, contrastRatio and expectedContrastRatio.
      data: [...node.any, ...node.all, ...node.none].map((check) => ({ id: check.id, message: check.message, data: check.data })),
    })),
  }));
}

test.describe('sitemap', () => {
  test('dist/sitemap.xml exists and lists every known route', () => {
    expect(sitemap.ok, sitemap.ok ? undefined : sitemap.error).toBe(true);
    if (!sitemap.ok) {
      return;
    }
    const missing = KNOWN_ROUTES.filter((route) => !sitemap.routes.includes(route));
    expect(missing, 'routes from the information architecture that are missing from sitemap.xml').toEqual([]);
  });
});

/** Runs axe on the page as it is now and fails on any violation, with the details attached. */
async function expectNoViolations(page: Page, testInfo: TestInfo, route: string, state = '') {
  const results = await new AxeBuilder({ page }).withTags(AXE_TAGS).analyze();
  const where = state ? `${route} with ${state}` : route;

  if (results.violations.length > 0) {
    await testInfo.attach(`axe-violations-${testInfo.project.name}${where.replace(/[/ ]/g, '_')}.json`, {
      body: JSON.stringify({ url: page.url(), viewport: page.viewportSize(), violations: summarise(results.violations) }, null, 2),
      contentType: 'application/json',
    });
  }

  const report = results.violations.map((violation) => {
    const targets = violation.nodes.map((node) => node.target.join(' ')).join(' | ');
    return `${violation.id} [${violation.impact}] ${violation.help}: ${targets}`;
  });
  expect(report, `axe violations on ${where} at ${testInfo.project.name} (details in the attached JSON)`).toEqual([]);
}

for (const route of routes) {
  test(`accessibility sweep ${route}`, async ({ page }, testInfo) => {
    await page.goto(href(route));

    // A prerendered page: one landmark, one heading, a real title. Guards against a blank page.
    await expect(page.locator('main#main-content')).toHaveCount(1);
    await expect(page.locator('h1')).toHaveCount(1);
    await expect(page.locator('h1')).not.toBeEmpty();
    await expect(page).toHaveTitle(new RegExp(SITE_NAME));
    await settleAnimations(page);

    await expectNoViolations(page, testInfo, route);
  });
}

/**
 * States a page does not load in, so the sweep above never sees them: a view that the stylesheet
 * shows only when its option is chosen, and answers inside closed disclosures. axe skips what is
 * not rendered, so each state is opened first and then audited like a page.
 */
const STATES: ReadonlyArray<{ route: string; state: string; open: (page: Page) => Promise<void> }> = [
  {
    route: '/',
    state: 'the shared capabilities by route',
    open: async (page) => {
      await page.locator('label[for="capability-view-route"]').click();
      await expect(page.locator('[data-capability-views] [data-view="route"] [data-route-card]').first()).toBeVisible();
    },
  },
  {
    route: '/start/which-project/',
    state: 'every situation open',
    open: async (page) => {
      const situations = page.locator('details[data-situation]');
      await situations.evaluateAll((all) => all.forEach((details) => ((details as HTMLDetailsElement).open = true)));
      await expect(situations.first().locator('dl')).toBeVisible();
    },
  },
  {
    route: '/reference/security/',
    state: 'the security controls by layer',
    open: async (page) => {
      await page.locator('label[for="security-view-layer"]').click();
      await expect(page.locator('[data-security-views] [data-view="layer"] [data-layer]').first()).toBeVisible();
    },
  },
  {
    route: '/reference/security/',
    state: 'the self-check with ticks and its summary shown',
    open: async (page) => {
      const check = page.locator('#self-check');
      for (const statement of ['readiness-pipeline', 'cost-budget', 'governance-policy', 'governance-audit']) {
        await check.locator(`input[data-statement="${statement}"]`).check();
      }
      await expect(check.locator('[data-score]')).toHaveText('4 of 15');
      // Without a clipboard the summary is shown to copy by hand: the state with the most on screen.
      await page.evaluate(() => Object.defineProperty(navigator, 'clipboard', { configurable: true, value: undefined }));
      await check.getByRole('button', { name: 'Copy summary' }).click();
      await expect(check.locator('[data-self-check-manual] textarea')).toBeVisible();
    },
  },
  {
    route: '/reference/security/',
    state: 'ticks carried to the three questions of the concept page',
    open: async (page) => {
      const check = page.locator('#self-check');
      for (const statement of ['governance-policy', 'cost-budget']) {
        await check.locator(`input[data-statement="${statement}"]`).check();
      }
      // A link of the site, so the ticks are still there on the page it opens.
      await check.locator('a[href$="#question-governance"]').first().click();
      await expect(page.locator('[data-question-score="governance"]')).toContainText('1 of 5');
      await expect(page.locator('h1')).toHaveCount(1);
    },
  },
];

for (const { route, state, open } of STATES) {
  test(`accessibility sweep ${route} with ${state}`, async ({ page }, testInfo) => {
    await page.goto(href(route));
    await expect(page.locator('h1')).toHaveCount(1);
    await open(page);
    // Audited from the top of the page, like the sweep above. Opening a state can leave the page at a
    // position where the sticky header covers half of a control, and axe then reports that control as
    // too small a target: a finding about the position, not about the control.
    await page.evaluate(() => window.scrollTo({ top: 0, left: 0, behavior: 'instant' }));
    await settleAnimations(page);

    await expectNoViolations(page, testInfo, route, state);
  });
}
