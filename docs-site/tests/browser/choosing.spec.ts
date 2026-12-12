/**
 * Browser gates for the ways to choose a project: by situation and by route on the comparison page,
 * the shared capabilities by route on Home, the three routes on the capability contracts page, and
 * "Where it fits" on each project page.
 *
 * What a unit test cannot see is checked here: that a view is really shown or hidden by the
 * stylesheet, that the switch and the disclosures work before any script has run, that a table's
 * scroll hint shows exactly when the table scrolls, and that a link with a fragment lands on
 * something.
 */
import { expect, test, type APIRequestContext, type Page } from '@playwright/test';
import { BASE_PATH, PROJECT_IDS, href, isVerbatimMarkdownRoute, sweepRoutes } from './routes';

const ROUTE_IDS = ['own-stack', 'managed-runtime', 'managed-platform'] as const;

/** Widths around the point where the route table stops fitting, and the project viewports. */
const TABLE_WIDTHS = [320, 390, 768, 928, 929, 930, 1100, 1440];

async function overflow(page: Page) {
  return page.evaluate(() => Math.max(document.documentElement.scrollWidth, document.body.scrollWidth) - window.innerWidth);
}

/**
 * The tops of each card's lines, and the left edge of each card. Cards that sit side by side are
 * read across, so a line has to be at one height in all of them.
 */
async function routeCardLines(page: Page, list: string) {
  return page.locator(`${list} [data-route-card]`).evaluateAll((cards) =>
    cards.map((card) => ({
      left: Math.round(card.getBoundingClientRect().left),
      tops: Array.from(card.children, (line) => Math.round(line.getBoundingClientRect().top)),
    })),
  );
}

function expectSharedRows(cards: { left: number; tops: number[] }[], where: string) {
  expect(cards, where).toHaveLength(ROUTE_IDS.length);
  const sideBySide = new Set(cards.map((card) => card.left)).size === cards.length;
  if (!sideBySide) return false;
  const [first, ...others] = cards;
  for (const card of others) {
    expect(card.tops.length, where).toBe(first.tops.length);
    card.tops.forEach((top, line) => expect(Math.abs(top - first.tops[line]), `${where}, line ${line + 1}`).toBeLessThanOrEqual(1));
  }
  return true;
}

/** True when the element named by the URL's fragment is in the window. */
async function landedOn(page: Page, id: string) {
  await expect(page).toHaveURL(new RegExp(`#${id}$`));
  await expect(page.locator(`[id="${id}"]`)).toBeInViewport();
}

test.describe('shared capabilities on Home, by project or by route', () => {
  test('shows the stack first, and the three routes when their option is chosen', async ({ page }) => {
    await page.goto(href('/'));
    const views = page.locator('[data-capability-views]');
    const byProject = views.locator('[data-view="project"]');
    const byRoute = views.locator('[data-view="route"]');
    await expect(views.getByRole('radio', { name: 'By project' })).toBeChecked();
    await expect(byProject).toBeVisible();
    await expect(byRoute).toBeHidden();

    await views.locator('label[for="capability-view-route"]').click();
    await expect(views.getByRole('radio', { name: 'By route' })).toBeChecked();
    await expect(byRoute).toBeVisible();
    await expect(byProject).toBeHidden();
    await expect(byRoute.locator('[data-route-card]')).toHaveCount(ROUTE_IDS.length);
    for (const card of await byRoute.locator('[data-route-card]').all()) {
      await expect(card.locator('[data-route-layers] [data-capability]')).toHaveCount(10);
    }
    expect(await overflow(page), 'the route view must not make the page wider than the window').toBeLessThanOrEqual(0);

    await views.locator('label[for="capability-view-project"]').click();
    await expect(byProject).toBeVisible();
    await expect(byRoute).toBeHidden();
  });

  test('can be worked from the keyboard, and shows where the focus is', async ({ page }) => {
    await page.goto(href('/'));
    const views = page.locator('[data-capability-views]');
    const project = views.getByRole('radio', { name: 'By project' });
    const route = views.getByRole('radio', { name: 'By route' });
    await project.focus();
    await page.keyboard.press('ArrowRight');
    await expect(route).toBeChecked();
    await expect(route).toBeFocused();
    await expect(views.locator('[data-view="route"]')).toBeVisible();
    // The option itself is hidden from sight, so its label carries the focus ring.
    const ring = await views.locator('label[for="capability-view-route"]').evaluate((label) => {
      const style = getComputedStyle(label);
      return { style: style.outlineStyle, width: Number.parseFloat(style.outlineWidth) };
    });
    expect(ring.style).not.toBe('none');
    expect(ring.width).toBeGreaterThanOrEqual(2);
    await page.keyboard.press('ArrowLeft');
    await expect(project).toBeChecked();
    await expect(views.locator('[data-view="project"]')).toBeVisible();
  });

  test('keeps the route view inside the window at every reflow width', async ({ page }) => {
    await page.goto(href('/'));
    await page.locator('label[for="capability-view-route"]').click();
    await expect(page.locator('[data-capability-views] [data-view="route"]')).toBeVisible();
    const height = page.viewportSize()?.height ?? 900;
    for (const width of [320, 390, 1100, 1440]) {
      await page.setViewportSize({ width, height });
      await page.waitForFunction((expected) => window.innerWidth === expected, width);
      expect(await overflow(page), `at ${width}px`).toBeLessThanOrEqual(0);
    }
  });

  test('keeps each line at one height in the three cards where they sit side by side', async ({ page }) => {
    await page.goto(href('/'));
    await page.locator('label[for="capability-view-route"]').click();
    await expect(page.locator('[data-capability-views] [data-view="route"]')).toBeVisible();
    const height = page.viewportSize()?.height ?? 900;
    let sideBySide = 0;
    // The third route's name takes two lines in a narrow column and one in a wide one.
    for (const width of [390, 1024, 1100, 1440, 1920]) {
      await page.setViewportSize({ width, height });
      await page.waitForFunction((expected) => window.innerWidth === expected, width);
      const cards = await routeCardLines(page, '[data-capability-views] [data-view="route"]');
      if (expectSharedRows(cards, `Home at ${width}px`)) sideBySide += 1;
    }
    expect(sideBySide, 'widths at which the cards sat side by side').toBe(4);
  });

  test('leads from a route to its card on the comparison page, and from the roles to the situations', async ({ page }) => {
    await page.goto(href('/'));
    await page.locator('label[for="capability-view-route"]').click();
    await page.getByRole('link', { name: 'Route 2 in detail' }).click();
    await expect(page).toHaveURL(new RegExp(`${href('/start/which-project/')}#route-managed-runtime$`));
    await expect(page.locator('#route-managed-runtime')).toBeInViewport();

    await page.goto(href('/'));
    await page.getByRole('link', { name: 'Start from your situation instead' }).click();
    await expect(page).toHaveURL(new RegExp(`${href('/start/which-project/')}#by-situation$`));
    await expect(page.locator('#by-situation')).toBeInViewport();
  });
});

test.describe('by situation and by route on the comparison page', () => {
  test('keeps every answer closed until it is asked for, then shows it with its links', async ({ page }) => {
    await page.goto(href('/start/which-project/'));
    const situations = page.locator('[data-situation]');
    expect(await situations.count()).toBeGreaterThanOrEqual(8);
    for (const details of await situations.all()) {
      await expect(details).not.toHaveAttribute('open');
    }
    const first = situations.first();
    await expect(first.locator('dl')).toBeHidden();
    await first.locator('summary').click();
    await expect(first).toHaveAttribute('open', '');
    await expect(first.locator('dl')).toBeVisible();
    expect(await first.locator('dl a').count()).toBeGreaterThanOrEqual(4);
    expect(await overflow(page), 'an open answer must not make the page wider than the window').toBeLessThanOrEqual(0);
  });

  test('takes a reader from a situation to the card of its route', async ({ page }) => {
    await page.goto(href('/start/which-project/'));
    const first = page.locator('[data-situation]').first();
    await first.locator('summary').click();
    const link = first.locator('a[href^="#route-"]').first();
    const target = ((await link.getAttribute('href')) ?? '').slice(1);
    expect(ROUTE_IDS.map((id) => `route-${id}`)).toContain(target);
    await link.click();
    await landedOn(page, target);
  });

  test('shows the three routes with their detail, and says in the comparison which routes a project is on', async ({ page }) => {
    await page.goto(href('/start/which-project/'));
    const cards = page.locator('#by-route [data-route-card]');
    await expect(cards).toHaveCount(ROUTE_IDS.length);
    for (const id of ROUTE_IDS) {
      const card = page.locator(`#route-${id}`);
      await expect(card).toBeVisible();
      await expect(card.locator('[data-route-layers] [data-capability]')).toHaveCount(10);
      await expect(card).toContainText('Try it hands-on');
    }
    // The comparison is a table on a wide window and a list of cards on a narrow one: one of the two is shown.
    for (const id of PROJECT_IDS) {
      const shown = page.locator(`[data-routes-served="${id}"]:visible`);
      await expect(shown, id).toHaveCount(1);
      await expect(shown.locator('a[href^="#route-"]').first()).toBeVisible();
    }
  });

  test('keeps each line at one height in the three cards where they sit side by side', async ({ page }) => {
    await page.goto(href('/start/which-project/'));
    const height = page.viewportSize()?.height ?? 900;
    let sideBySide = 0;
    // When a route fits is said in two lines or three, by the width of the column.
    for (const width of [390, 1024, 1100, 1440, 1920]) {
      await page.setViewportSize({ width, height });
      await page.waitForFunction((expected) => window.innerWidth === expected, width);
      const cards = await routeCardLines(page, '#by-route');
      if (expectSharedRows(cards, `the comparison page at ${width}px`)) sideBySide += 1;
    }
    expect(sideBySide, 'widths at which the cards sat side by side').toBe(4);
  });
});

test.describe('the three routes on the capability contracts page', () => {
  test('follow the capability matrix, as cards, a table and a ladder, with no tabs', async ({ page }) => {
    await page.goto(href('/concepts/capability-contracts/'));
    const section = page.locator('#routes');
    await expect(section.getByRole('heading', { level: 2 })).toHaveText('Three routes to the same contracts');
    await expect(section.locator('[role="tab"], [role="tablist"], [role="tabpanel"]')).toHaveCount(0);
    for (const id of ROUTE_IDS) {
      await expect(section.locator(`#route-${id}`)).toBeVisible();
    }
    // The section comes after the matrix it reads from, and before the part on replacing an implementation.
    const order = await page.evaluate(() => Array.from(document.querySelectorAll('main section[id]'), (element) => element.id));
    expect(order.indexOf('matrix')).toBeGreaterThanOrEqual(0);
    expect(order.indexOf('routes')).toBe(order.indexOf('matrix') + 1);
    expect(order.indexOf('replacing')).toBe(order.indexOf('routes') + 1);

    const table = section.locator('[data-route-table]');
    await expect(table.locator('tbody tr')).toHaveCount(10);
    const cells = table.locator('tbody td[data-owner]');
    await expect(cells).toHaveCount(30);
    // Who runs a capability is said in words; where the sample runs it, the posture is an icon and a label.
    for (const cell of await cells.all()) {
      const owner = await cell.getAttribute('data-owner');
      const text = (await cell.innerText()).trim();
      if (owner === 'sample') {
        await expect(cell.locator('[data-posture] svg')).toBeAttached();
        expect(text.length).toBeGreaterThan(0);
      } else {
        expect(text).toBe('You run it');
      }
    }
    await expect(section.locator('[data-route-next]')).toHaveCount(ROUTE_IDS.length);
  });

  test('shows the scroll hint exactly when the table is wider than its region', async ({ page }) => {
    await page.goto(href('/concepts/capability-contracts/'));
    const region = page.getByRole('region', { name: 'Who runs each capability, by route' });
    const hint = page.getByText('The table is wider than the screen. Scroll it sideways to see every route.');
    const height = page.viewportSize()?.height ?? 900;
    for (const width of TABLE_WIDTHS) {
      await page.setViewportSize({ width, height });
      await page.waitForFunction((expected) => window.innerWidth === expected, width);
      // One pixel does not count as scrolling: the region itself allows for it (useIsScrollable).
      const scrolls = await region.evaluate((element) => element.scrollWidth > element.clientWidth + 1);
      expect(await hint.isVisible(), `the hint at ${width}px, where the table ${scrolls ? 'scrolls' : 'fits'}`).toBe(scrolls);
      // A region that scrolls can be reached and scrolled from the keyboard, and one that fits is not a tab stop.
      if (scrolls) await expect(region, `at ${width}px`).toHaveAttribute('tabindex', '0');
      else await expect(region, `at ${width}px`).not.toHaveAttribute('tabindex');
      expect(await overflow(page), `the page at ${width}px`).toBeLessThanOrEqual(0);
    }
  });

  test('links the table to the cards above it and to the rows of the matrix', async ({ page }) => {
    await page.goto(href('/concepts/capability-contracts/'));
    const table = page.locator('[data-route-table]');
    await table.locator('thead a[href="#route-managed-platform"]').click();
    await landedOn(page, 'route-managed-platform');
    await table.locator('tbody a[href="#matrix-registry"]').click();
    await landedOn(page, 'matrix-registry');
  });
});

test.describe('where a project fits', () => {
  for (const id of PROJECT_IDS) {
    test(`/projects/${id}/ opens with the routes it serves, the questions it helps to answer and the projects beside it`, async ({ page }) => {
      await page.goto(href(`/projects/${id}/`));
      const section = page.locator('#where-it-fits');
      await expect(section.getByRole('heading', { level: 2 })).toHaveText('Where it fits');
      // The first section of the page body, before "What it is".
      const first = await page.evaluate(() => document.querySelector('main section[id]')?.id);
      expect(first).toBe('where-it-fits');
      expect(await section.locator('[data-fit-route]').count()).toBeGreaterThan(0);
      expect(await section.locator('[data-fit-question]').count()).toBeGreaterThan(0);
      expect(await section.locator('[data-fit-neighbour]').count()).toBeGreaterThan(0);
      // Every capability is named with the posture its cell in the matrix has: an icon and a label.
      for (const badge of await section.locator('[data-fit-question] [data-posture]').all()) {
        await expect(badge.locator('svg')).toBeAttached();
        expect((await badge.innerText()).trim().length).toBeGreaterThan(0);
      }
      expect(await overflow(page)).toBeLessThanOrEqual(0);
    });
  }

  test('leads from a project to its route, to a question and to a row of the matrix', async ({ page }) => {
    await page.goto(href('/projects/mcp-gateway/'));
    await page.locator('#where-it-fits [data-fit-route="own-stack"] a').click();
    await expect(page).toHaveURL(new RegExp(`${href('/start/which-project/')}#route-own-stack$`));
    await expect(page.locator('#route-own-stack')).toBeInViewport();

    await page.goto(href('/projects/mcp-gateway/'));
    await page.locator('#where-it-fits [data-fit-question="governance"] a').first().click();
    await expect(page).toHaveURL(new RegExp(`${href('/concepts/agent-factory/')}#question-governance$`));
    await expect(page.locator('#question-governance')).toBeInViewport();

    await page.goto(href('/projects/mcp-gateway/'));
    await page.locator('#where-it-fits [data-fit-question="governance"] a[href*="#matrix-tool-gateway"]').click();
    await expect(page).toHaveURL(new RegExp(`${href('/concepts/capability-contracts/')}#matrix-tool-gateway$`));
    await expect(page.locator('#matrix-tool-gateway')).toBeInViewport();
  });
});

test.describe('before any script has run', () => {
  test.use({ javaScriptEnabled: false });

  test('the shared capabilities switch to the routes and back', async ({ page }) => {
    await page.goto(href('/'));
    const views = page.locator('[data-capability-views]');
    await expect(views.locator('[data-view="project"]')).toBeVisible();
    await expect(views.locator('[data-view="route"]')).toBeHidden();
    await views.locator('label[for="capability-view-route"]').click();
    await expect(views.locator('[data-view="route"]')).toBeVisible();
    await expect(views.locator('[data-view="project"]')).toBeHidden();
    await expect(views.locator('[data-view="route"] [data-route-card]')).toHaveCount(ROUTE_IDS.length);
    await views.locator('label[for="capability-view-project"]').click();
    await expect(views.locator('[data-view="project"]')).toBeVisible();
  });

  test('a situation opens, and the routes and the table are in the page', async ({ page }) => {
    await page.goto(href('/start/which-project/'));
    const first = page.locator('[data-situation]').first();
    await expect(first.locator('dl')).toBeHidden();
    await first.locator('summary').click();
    await expect(first.locator('dl')).toBeVisible();
    await expect(page.locator('#by-route [data-route-card]')).toHaveCount(ROUTE_IDS.length);

    await page.goto(href('/concepts/capability-contracts/'));
    await expect(page.locator('#routes [data-route]')).toHaveCount(ROUTE_IDS.length);
    await expect(page.locator('#routes [data-route-table] tbody tr')).toHaveCount(10);
    await expect(page.locator('#routes [data-route-next]')).toHaveCount(ROUTE_IDS.length);

    await page.goto(href('/projects/blueprint/'));
    await expect(page.locator('#where-it-fits [data-fit-route]').first()).toBeVisible();
  });
});

/* ------------------------------------------------------------------ links with a fragment */

const { routes } = sweepRoutes();

/** The prerendered page of a route, fetched once. */
async function pageSource(request: APIRequestContext, cache: Map<string, string | null>, route: string) {
  if (!cache.has(route)) {
    const response = await request.get(href(route));
    cache.set(route, response.ok() ? await response.text() : null);
  }
  return cache.get(route) ?? null;
}

function hasId(html: string, id: string) {
  return html.includes(`id="${id.replace(/&/g, '&amp;').replace(/"/g, '&quot;')}"`);
}

test.describe('links with a fragment', () => {
  test('land on an element that is in the prerendered page they point to', async ({ request }, testInfo) => {
    test.skip(testInfo.project.name !== 'desktop', 'the prerendered pages are the same in every project');
    test.setTimeout(180_000);
    const cache = new Map<string, string | null>();
    const broken: string[] = [];
    let checked = 0;

    // Pages of repository Markdown are rendered as they are written; their own links are not this site's copy.
    for (const route of routes.filter((entry) => !isVerbatimMarkdownRoute(entry))) {
      const html = await pageSource(request, cache, route);
      expect(html, `${route} is served`).not.toBeNull();
      if (html === null) continue;
      const links = [...html.matchAll(/<a\b[^>]*\bhref="([^"]*#[^"]*)"/g)].map((match) => match[1].replace(/&amp;/g, '&'));
      for (const link of new Set(links)) {
        if (/^[a-z][a-z0-9+.-]*:/i.test(link) || link.startsWith('//')) continue;
        const [path, rawFragment] = link.split('#');
        if (!rawFragment) continue;
        const fragment = decodeURIComponent(rawFragment);
        let target = route;
        if (path) {
          if (!path.startsWith(BASE_PATH)) {
            broken.push(`${route}: ${link} leaves the site's base path`);
            continue;
          }
          target = `/${path.slice(BASE_PATH.length)}`;
        }
        const targetHtml = await pageSource(request, cache, target);
        checked += 1;
        if (targetHtml === null) broken.push(`${route}: ${link} points to a page that is not served`);
        else if (!hasId(targetHtml, fragment)) broken.push(`${route}: ${link} has no element with that id on ${target}`);
      }
    }

    expect(checked, 'links with a fragment were found').toBeGreaterThan(50);
    expect(broken).toEqual([]);
  });
});
