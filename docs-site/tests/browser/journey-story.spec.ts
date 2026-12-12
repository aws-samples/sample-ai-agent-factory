import { expect, test, type Page } from '@playwright/test';
import { href } from './routes';

/** Widest window that still gets the stacked layout, where the text scrolls over the pinned picture. */
const STACKED_MAX_WIDTH = 820;

/** Windows of the side-by-side layout, from its narrowest to a wide desktop screen. */
const SIDE_BY_SIDE_WINDOWS = [
  { width: 1024, height: 768 },
  { width: 1101, height: 800 },
  { width: 1280, height: 800 },
  { width: 1440, height: 900 },
  { width: 1920, height: 1080 },
  { width: 2560, height: 1440 },
];

/**
 * Windows in which the story's pause button shows beside the background's: the narrowest one, the two
 * widths between which the background's button gains its words (the second is a common laptop size),
 * one more laptop size, and the side-by-side windows above.
 */
const TWO_BUTTON_WINDOWS = [
  { width: 821, height: 700 },
  { width: 1279, height: 800 },
  { width: 1280, height: 720 },
  { width: 1366, height: 768 },
  ...SIDE_BY_SIDE_WINDOWS,
];

/** From this width the background's button shows its words; below it, its icon alone. */
const BACKGROUND_WORDS_FROM = 1280;

/**
 * With its words the background's button is as wide as they are in the reader's font: 161 px with one
 * system font, 179 px with another. Its place must not rely on that, so it is also measured at this width.
 */
const WIDE_BACKGROUND_BUTTON = 210;

/**
 * Windows of the stacked layout, as a browser has them on a phone or a small tablet. They are shorter
 * than the screens: the browser's bars take 100 to 180 px. 390 by 844 is the size of the mobile project.
 */
const STACKED_WINDOWS = [
  { width: 320, height: 568 },
  { width: 360, height: 640 },
  { width: 375, height: 548 },
  { width: 390, height: 664 },
  { width: 390, height: 844 },
  { width: 412, height: 732 },
  { width: 430, height: 740 },
  { width: 600, height: 800 },
  { width: 768, height: 954 },
  { width: 820, height: 1100 },
];

/** Scrolls a chapter to the middle of the window, as a reader who is in that chapter has it. */
async function centre(page: Page, selector: string) {
  await page.locator(selector).evaluate((element) => {
    const rect = element.getBoundingClientRect();
    window.scrollTo({ top: window.scrollY + rect.top - (window.innerHeight - rect.height) / 2, behavior: 'instant' });
  });
}

/** Scrolls a chapter's text fully into view, its last line a little above the window's lower edge. */
async function readingPosition(page: Page, selector: string) {
  await page.locator(selector).evaluate((element) => {
    const rect = element.firstElementChild!.getBoundingClientRect();
    window.scrollTo({ top: window.scrollY + rect.bottom - (window.innerHeight - 24), behavior: 'instant' });
  });
}

/**
 * The sheet that travels under a chapter's text where the text scrolls over the picture: whether it is
 * painted, how far it reaches, and whether it made the page wider than the window.
 */
async function sheetUnderText(page: Page, chapter: string) {
  return page.locator(chapter).evaluate((element) => {
    const sheet = getComputedStyle(element.firstElementChild!, '::before');
    return {
      painted: sheet.content !== 'none' && sheet.position === 'absolute' && sheet.backgroundImage.includes('gradient'),
      width: Number.parseFloat(sheet.width),
      above: -Number.parseFloat(sheet.top),
      below: -Number.parseFloat(sheet.bottom),
      window: document.documentElement.clientWidth,
      sideways: document.documentElement.scrollWidth - document.documentElement.clientWidth,
    };
  });
}

/**
 * Where the picture on screen and the words of a chapter meet. Both are measured as drawn: every
 * shape and label of the scene that is displayed, and every line of the chapter's text, not the
 * boxes they sit in.
 */
async function pictureMeetsText(page: Page, chapter: string) {
  return page.locator(chapter).evaluate((element) => {
    const layer = document.querySelector('[data-scene] > [data-active="true"]');
    const drawn = Array.from(layer?.querySelectorAll('svg') ?? [])
      .filter((drawing) => getComputedStyle(drawing).display !== 'none')
      .flatMap((drawing) => Array.from(drawing.querySelectorAll('rect, text, path, circle')))
      .map((shape) => ({ name: shape.tagName, rect: shape.getBoundingClientRect() }))
      .filter(({ rect }) => rect.width > 0 || rect.height > 0);
    const lines = Array.from(element.querySelectorAll('h1, h2, p, a, span')).flatMap((node) => {
      const range = document.createRange();
      range.selectNodeContents(node);
      return Array.from(range.getClientRects())
        .filter((rect) => rect.width > 1 && rect.height > 1)
        .map((rect) => ({ name: (node.textContent ?? '').trim().slice(0, 32), rect }));
    });
    const meetings: string[] = [];
    for (const shape of drawn) {
      for (const line of lines) {
        const width = Math.min(shape.rect.right, line.rect.right) - Math.max(shape.rect.left, line.rect.left);
        const height = Math.min(shape.rect.bottom, line.rect.bottom) - Math.max(shape.rect.top, line.rect.top);
        if (width > 0.5 && height > 0.5) meetings.push(`${shape.name} meets "${line.name}" by ${Math.round(width)} px`);
      }
    }
    return { shapes: drawn.length, lines: lines.length, meetings };
  });
}

/** The homepage's scroll story is progressive enhancement: links and headings work before motion. */
test.describe('home journey story', () => {
  test('activates each stage with native scrolling and preserves the project picker', async ({ page }) => {
    await page.goto(href('/'));
    const story = page.locator('section[data-story-stage]').first();
    for (const stage of ['learn', 'build', 'govern', 'scale']) {
      await page.locator(`#story-${stage}`).scrollIntoViewIfNeeded();
      await page.locator(`#story-${stage}`).evaluate((element) => {
        const rect = element.getBoundingClientRect();
        window.scrollTo({ top: window.scrollY + rect.top - (window.innerHeight - rect.height) / 2, behavior: 'instant' });
      });
      await expect(story).toHaveAttribute('data-story-stage', stage);
      await expect(page.locator(`[data-scene="${stage}"] > [data-active="true"]`)).toHaveCount(1);
    }
    await page.locator('#tiles-heading').scrollIntoViewIfNeeded();
    await expect(page.getByRole('heading', { name: 'Pick a project' })).toBeVisible();
  });

  test('chapter links keep the homepage route and focus their destination', async ({ page }) => {
    await page.goto(href('/'));
    await page.getByRole('link', { name: 'Begin the journey' }).click();
    await expect(page).toHaveURL(/#story-learn$/);
    await expect(page.locator('#story-learn')).toBeInViewport();
    await expect(page.locator('h1')).toHaveText('Agentic AIFactory');
  });

  test('offers a working motion toggle and respects reduced motion', async ({ page, browser }) => {
    await page.goto(href('/'));
    const story = page.locator('section[data-story-stage]').first();
    const toggle = page.getByRole('button', { name: 'Pause story animations' });
    if (await toggle.isVisible()) {
      await toggle.click();
      await expect(story).toHaveAttribute('data-story-motion', 'static');
      await page.getByRole('button', { name: 'Play story animations' }).click();
      await expect(story).toHaveAttribute('data-story-motion', 'animated');
    }

    const context = await browser.newContext({ reducedMotion: 'reduce' });
    const reduced = await context.newPage();
    await reduced.goto(href('/'));
    await expect(reduced.locator('section[data-story-stage]').first()).toHaveAttribute('data-story-motion', 'static');
    await context.close();
  });

  test('keeps the two pause buttons apart, and both clear of the chapter links', async ({ page, browser }) => {
    test.skip((page.viewportSize()?.width ?? 0) <= STACKED_MAX_WIDTH, 'the stacked layout has no pause button for the story');
    test.setTimeout(120_000);

    type Box = { left: number; top: number; right: number; bottom: number };
    /** How far two boxes are apart; negative when they meet. */
    const apart = (a: Box, b: Box) =>
      Math.max(Math.max(a.left, b.left) - Math.min(a.right, b.right), Math.max(a.top, b.top) - Math.min(a.bottom, b.bottom));

    // Every window is measured before the test fails, so that one run names all of them.
    const problems: string[] = [];
    for (const viewport of TWO_BUTTON_WINDOWS) {
      const context = await browser.newContext({ viewport });
      const sized = await context.newPage();
      await sized.goto(href('/'));
      const pinned = sized.locator('[data-story-viewport]');
      await expect(pinned.getByRole('button', { name: /^(Pause|Play) story animations$/ })).toBeVisible();
      // The background is mounted after the first paint, so its button arrives a moment later.
      const background = pinned.getByRole('button', { name: /^(Pause|Play) background$/ });
      await expect(background).toBeVisible();
      const words = viewport.width >= BACKGROUND_WORDS_FROM;
      // Without its words the button is a square, whatever the font; its name is the same either way.
      const own = await background.evaluate((button) => {
        const box = button.getBoundingClientRect();
        const icon = button.querySelector('svg')?.getBoundingClientRect();
        return {
          width: box.width,
          // The icon at its size and inside the button: the words beside it must not squeeze it out.
          icon: icon !== undefined && icon.width >= 12 && icon.left >= box.left && icon.right <= box.right,
        };
      });
      if (words && own.width <= 100) problems.push(`the background's button is ${own.width} px wide at ${viewport.width} px, where it shows its words`);
      if (!words && own.width > 32) problems.push(`the background's button is ${own.width} px wide at ${viewport.width} px, where it shows its icon alone`);
      if (!own.icon) problems.push(`the background's button shows no icon at ${viewport.width} px`);
      for (const width of words ? ['its own width', `a width of ${WIDE_BACKGROUND_BUTTON} px`] : ['its own width']) {
        if (width !== 'its own width') {
          await background.evaluate((button, wide) => {
            (button as HTMLElement).style.minWidth = `${wide}px`;
          }, WIDE_BACKGROUND_BUTTON);
        }
        const where = `${viewport.width} by ${viewport.height}, the background's button at ${width}`;
        const boxes = await pinned.evaluate((element) => {
          const box = (node: Element) => {
            const rect = node.getBoundingClientRect();
            return { left: rect.left, top: rect.top, right: rect.right, bottom: rect.bottom };
          };
          return { pinned: box(element), links: box(element.querySelector('nav')!), buttons: Array.from(element.querySelectorAll('button'), box) };
        });
        expect(boxes.buttons, `the buttons of the pinned screen at ${where}`).toHaveLength(2);
        const [first, second] = boxes.buttons as [Box, Box];
        if (apart(first, second) < 8) problems.push(`the two pause buttons are ${apart(first, second)} px apart at ${where}`);
        for (const button of [first, second]) {
          if (apart(button, boxes.links) < 8) problems.push(`a pause button is ${apart(button, boxes.links)} px from the chapter links at ${where}`);
          const inside =
            button.left >= boxes.pinned.left && button.right <= boxes.pinned.right && button.top >= boxes.pinned.top && button.bottom <= boxes.pinned.bottom;
          if (!inside) problems.push(`a pause button is outside the pinned screen at ${where}`);
        }
      }
      await context.close();
    }
    expect(problems).toEqual([]);
  });

  test('opens with the picture of the platform, in the drawing made for the window', async ({ page }) => {
    await page.goto(href('/'));
    const stacked = (page.viewportSize()?.width ?? 0) <= STACKED_MAX_WIDTH;
    const shown = page.locator(`[data-scene] svg[data-drawing="${stacked ? 'compact' : 'wide'}"]`);
    const other = page.locator(`[data-scene] svg[data-drawing="${stacked ? 'wide' : 'compact'}"]`);
    await expect(page.locator('[data-scene="intro"] > [data-active="true"] svg[data-drawing]')).toHaveCount(2);
    await expect(shown).toBeVisible();
    await expect(other).toBeHidden();

    // The drawing on screen has the three uses, and names the platform, alone, as this repository.
    for (const title of ['Software delivery', 'Day-to-day work', 'Business processes']) {
      // The narrow drawing sets a title on two lines, one word each.
      for (const part of stacked ? title.split(' ') : [title]) {
        await expect(shown.getByText(part, { exact: true })).toHaveCount(1);
      }
    }
    await expect(shown.getByText('SHARED BY ALL THREE', { exact: true })).toHaveCount(1);
    await expect(shown.getByText('The governed platform', { exact: true })).toHaveCount(1);
    await expect(shown.getByText('THIS REPOSITORY', { exact: true })).toHaveCount(1);
    await expect(shown.getByText('DATA FOUNDATION', { exact: true })).toHaveCount(1);

    // On a narrow window the chapter links sit above the picture's box: the drawing starts below them.
    if (stacked) {
      const links = await page.getByRole('navigation', { name: 'Journey chapters' }).boundingBox();
      const frame = await shown.locator('rect').first().boundingBox();
      expect(links && frame && frame.y >= links.y + links.height, 'the drawing runs under the chapter links').toBe(true);
    }

    // The gradients and filters every scene refers to are in a drawing that is displayed. One that is
    // not would take them with it, and the cards would lose their fill and their shadow.
    const definitions = await page.evaluate(() =>
      ['story-layer-gradient', 'story-glow', 'story-shadow'].map((id) => {
        const matches = document.querySelectorAll(`[id="${id}"]`);
        const owner = matches[0]?.closest('svg');
        return { id, count: matches.length, displayed: owner ? getComputedStyle(owner).display !== 'none' : false };
      }),
    );
    for (const definition of definitions) {
      expect(definition, definition.id).toMatchObject({ count: 1, displayed: true });
    }
  });

  test('says in each chapter what the samples do for a platform, with its sourced facts', async ({ page }) => {
    await page.goto(href('/'));
    await expect(page.locator('h1')).toHaveText('Agentic AIFactory');
    const intro = page.getByRole('region', { name: 'Agentic AI Factory introduction' });
    await expect(intro.getByText('Enterprise agentic AI samples on AWS', { exact: true })).toBeVisible();
    await expect(intro).toContainText('These samples show the governed platform they share');
    await expect(page.locator('#story-learn')).toContainText('See what a shared foundation saves before you commit to one.');
    await expect(page.locator('#story-build')).toContainText('A new team does not begin with an empty page.');
    await expect(page.locator('#story-govern')).toContainText('Control comes first, the use case second.');
    await expect(page.locator('#story-scale')).toContainText('the shared layer exists once');
    await expect(page.locator('#story-scale')).toContainText('An optional portal shows one inventory of every agent.');

    // The short facts under a chapter are shown where there is room for them, beside the picture.
    const stacked = (page.viewportSize()?.width ?? 0) <= STACKED_MAX_WIDTH;
    for (const [chapter, fact] of [['#story-build', 'Six templates'], ['#story-scale', 'Operate the fleet']] as const) {
      const label = page.locator(chapter).getByText(fact, { exact: true });
      await expect(label).toHaveCount(1);
      if (stacked) await expect(label).toBeHidden();
      else await expect(label).toBeVisible();
    }
  });

  test('keeps the picture clear of the chapter text wherever the two sit side by side', async ({ page, browser }) => {
    test.skip((page.viewportSize()?.width ?? 0) <= STACKED_MAX_WIDTH, 'the stacked layout scrolls the text over the pinned picture');
    test.setTimeout(120_000);

    for (const viewport of SIDE_BY_SIDE_WINDOWS) {
      // Without motion the picture's box is where it belongs as soon as the stage changes.
      const context = await browser.newContext({ viewport, reducedMotion: 'reduce' });
      const sized = await context.newPage();
      await sized.goto(href('/'));
      const story = sized.locator('section[data-story-stage]').first();
      await expect(story).toHaveAttribute('data-story-motion', 'static');
      const where = `${viewport.width} by ${viewport.height}`;

      const intro = await pictureMeetsText(sized, 'section[aria-label="Agentic AI Factory introduction"]');
      expect(intro.shapes, `intro at ${where}: nothing is drawn`).toBeGreaterThan(10);
      expect(intro.lines, `intro at ${where}: no text was measured`).toBeGreaterThan(3);
      expect(intro.meetings, `intro at ${where}`).toEqual([]);
      // Beside the picture the text needs no sheet under it, and has none.
      expect((await sheetUnderText(sized, '#story-learn')).painted, `a sheet under the text at ${where}`).toBe(false);

      for (const stage of ['learn', 'build', 'govern', 'scale']) {
        await centre(sized, `#story-${stage}`);
        await expect(story).toHaveAttribute('data-story-stage', stage);
        await expect(sized.locator(`[data-scene="${stage}"] > [data-active="true"]`)).toHaveCount(1);
        const chapter = await pictureMeetsText(sized, `#story-${stage}`);
        expect(chapter.shapes, `${stage} at ${where}: nothing is drawn`).toBeGreaterThan(10);
        expect(chapter.lines, `${stage} at ${where}: no text was measured`).toBeGreaterThan(3);
        expect(chapter.meetings, `${stage} at ${where}`).toEqual([]);
      }
      await context.close();
    }
  });

  test('keeps the text readable on a narrow window, where it scrolls over the pinned picture', async ({ page, browser }) => {
    test.skip((page.viewportSize()?.width ?? 0) > STACKED_MAX_WIDTH, 'the side-by-side layout has its own check');
    test.setTimeout(180_000);
    const introSelector = 'section[aria-label="Agentic AI Factory introduction"]';

    for (const viewport of STACKED_WINDOWS) {
      const context = await browser.newContext({ viewport, reducedMotion: 'reduce' });
      const sized = await context.newPage();
      await sized.goto(href('/'));
      const story = sized.locator('section[data-story-stage]').first();
      await expect(story).toHaveAttribute('data-story-motion', 'static');
      const where = `${viewport.width} by ${viewport.height}`;

      // The first screen. The drawing sits under the chapter links and ends above the first line of the
      // intro, and the page title begins on that screen: the drawing gives way on a short window.
      const drawing = sized.locator('[data-scene] svg[data-drawing="compact"]');
      await expect(drawing, `the drawing for a narrow window at ${where}`).toBeVisible();
      const links = await sized.getByRole('navigation', { name: 'Journey chapters' }).boundingBox();
      const frame = await drawing.locator('rect').first().boundingBox();
      expect(links && frame && frame.y >= links.y + links.height, `intro at ${where}: the drawing runs under the chapter links`).toBe(true);
      const intro = await pictureMeetsText(sized, introSelector);
      expect(intro.shapes, `intro at ${where}: nothing is drawn`).toBeGreaterThan(10);
      expect(intro.lines, `intro at ${where}: no text was measured`).toBeGreaterThan(3);
      expect(intro.meetings, `intro at ${where}`).toEqual([]);
      const title = await sized.locator('h1').boundingBox();
      expect(title && title.y + 40 <= viewport.height, `intro at ${where}: the page title is below the first screen`).toBe(true);

      // Further down the text passes over the picture. A sheet in the band's colour, as wide as the
      // window, lies under every line of it, from above its first line to below its last.
      for (const chapter of [introSelector, '#story-learn', '#story-build', '#story-govern', '#story-scale']) {
        if (chapter !== introSelector) {
          await readingPosition(sized, chapter);
          await expect(story).toHaveAttribute('data-story-stage', chapter.replace('#story-', ''));
        }
        const sheet = await sheetUnderText(sized, chapter);
        expect(sheet.painted, `${chapter} at ${where}: no sheet under the text`).toBe(true);
        expect(sheet.width, `${chapter} at ${where}: the sheet is narrower than the window`).toBeGreaterThanOrEqual(sheet.window);
        expect(sheet.above, `${chapter} at ${where}: the sheet starts below the first line`).toBeGreaterThan(0);
        expect(sheet.below, `${chapter} at ${where}: the sheet ends above the last line`).toBeGreaterThan(0);
        expect(sheet.sideways, `${chapter} at ${where}: the page scrolls sideways`).toBe(0);
      }
      await context.close();
    }
  });
});
