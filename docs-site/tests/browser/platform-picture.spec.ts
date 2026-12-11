import { expect, test, type Page } from '@playwright/test';
import { href } from './routes';

const ROUTE = '/concepts/agent-factory/';

/** Boxes in page coordinates, read in one pass: scrolling between two reads would skew them. */
async function pageBoxes(page: Page, selector: string) {
  return page.locator(selector).evaluateAll((nodes) =>
    nodes.map((node) => {
      const rect = node.getBoundingClientRect();
      return { x: rect.left + window.scrollX, y: rect.top + window.scrollY, width: rect.width, height: rect.height };
    }),
  );
}

/** The concept page's figure and the three questions under it: what a reader sees, at this window. */
test.describe('the platform picture on the concept page', () => {
  test('shows three uses over one platform, in a row where there is room', async ({ page }) => {
    await page.goto(href(ROUTE));
    const figure = page.locator('[data-platform-picture]');
    await expect(figure).toHaveCount(1);
    const uses = figure.locator('[data-use]');
    await expect(uses).toHaveCount(3);
    await expect(uses.locator('h3')).toHaveText([
      'Agents that deliver software',
      'Agents for every employee',
      'Agents that run a process',
    ]);

    const boxes = await pageBoxes(page, '[data-platform-picture] [data-use]');
    const [platform] = await pageBoxes(page, '[data-platform-picture] [data-picture-platform]');
    expect(boxes).toHaveLength(3);
    expect(platform).toBeDefined();

    const inRow = (page.viewportSize()?.width ?? 0) >= 900;
    if (inRow) {
      // One row of equal cards, left to right, with the platform under all three of them.
      expect(new Set(boxes.map((box) => Math.round(box.y))).size).toBe(1);
      expect(new Set(boxes.map((box) => Math.round(box.height))).size).toBe(1);
      expect(boxes[0].x).toBeLessThan(boxes[1].x);
      expect(boxes[1].x).toBeLessThan(boxes[2].x);
      expect(Math.abs(platform.x - boxes[0].x)).toBeLessThanOrEqual(1);
      expect(Math.abs(platform.x + platform.width - (boxes[2].x + boxes[2].width))).toBeLessThanOrEqual(1);
    } else {
      // One under the other, each as wide as the platform.
      expect(boxes[0].y + boxes[0].height).toBeLessThanOrEqual(boxes[1].y);
      expect(boxes[1].y + boxes[1].height).toBeLessThanOrEqual(boxes[2].y);
      for (const box of boxes) expect(Math.abs(box.width - platform.width)).toBeLessThanOrEqual(1);
    }
    expect(platform.y).toBeGreaterThanOrEqual(boxes[2].y + boxes[2].height);

    // The platform is the one part marked as this repository, and it leads to the contracts.
    await expect(figure.getByText('This repository', { exact: true })).toHaveCount(1);
    await expect(figure.locator('[data-picture-platform]').getByText('This repository', { exact: true })).toBeVisible();
    await figure.getByRole('link', { name: 'The capability contracts' }).click();
    await expect(page).toHaveURL(/\/concepts\/capability-contracts\/$/);
  });

  test('names what each use needs, in chips that stay inside their card', async ({ page }) => {
    await page.goto(href(ROUTE));
    for (const use of await page.locator('[data-platform-picture] [data-use]').all()) {
      await use.scrollIntoViewIfNeeded();
      const card = await use.boundingBox();
      const chips = use.getByRole('list', { name: 'Needs from the platform:' }).getByRole('listitem');
      expect(await chips.count()).toBeGreaterThanOrEqual(2);
      for (const chip of await chips.all()) {
        const box = await chip.boundingBox();
        expect(card && box && box.x >= card.x && box.x + box.width <= card.x + card.width, await chip.innerText()).toBe(true);
      }
    }
  });

  test('answers three questions with nine controls, each with its project and its source', async ({ page }) => {
    await page.goto(href(ROUTE));
    const section = page.locator('#platform-first');
    await expect(section.getByRole('heading', { level: 2 })).toHaveText('Why the platform comes first');
    const cards = section.locator('[data-question]');
    await expect(cards.locator('h3')).toHaveText(['Production readiness', 'Cost', 'Governance']);

    const sources = section.getByRole('link', { name: /^source for: / });
    await expect(sources).toHaveCount(9);
    for (const source of await sources.all()) {
      await expect(source).toHaveAttribute('target', '_blank');
      await expect(source).toHaveAttribute(
        'href',
        /^https:\/\/github\.com\/aws-samples\/sample-ai-agent-factory\/blob\/main\/[\w./-]+\.md(#[\w-]+)?$/,
      );
    }
    // Every control says where it can be seen: a link to one of the four project pages.
    for (const control of await section.locator('[data-question] ul > li').all()) {
      await expect(control.locator('a[href*="/projects/"]')).not.toHaveCount(0);
    }

    // Three columns on a wide window, one on a phone. The cards rise into place as they are reached,
    // so this reads where the layout puts them, not where the movement has them at this moment.
    const tops = await cards.evaluateAll((nodes) => nodes.map((node) => (node as HTMLElement).offsetTop));
    const width = page.viewportSize()?.width ?? 0;
    if (width >= 1024) expect(new Set(tops).size).toBe(1);
    if (width < 640) expect(new Set(tops).size).toBe(3);
  });
});
