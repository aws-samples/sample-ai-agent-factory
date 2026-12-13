# Agentic AI Factory documentation site

Static, prerendered React + TypeScript + Vite site for the Agentic AI Factory repository. It renders the sub-project READMEs and docs from this repository at build time (MDX), ships no backend, makes no runtime network requests and bundles every asset from this repo.

## Prerequisites

- Node.js 22.12 or newer locally (`.nvmrc` pins 24, which CI uses)
- npm 10 or newer
- The lockfile pins the audited build/test toolchain (Vite 7.3.7 and Vitest 4.1.12); CI audits development dependencies as well as production dependencies
- `npm run audit` uses `scripts/audit.mjs` to fail on every high-severity advisory except the explicitly documented `GHSA-fc5q-39xc-vjpf` exception. That exception covers only the unpatched `picomatch` dependency used by the build toolchain and expires on 2027-01-31; remove it when a patched release is available. Any unrelated advisory fails the build.
- Python 3 (for `npm run validate:static`)

## Setup

```bash
npm ci
```

## Commands

| Command | Description |
|---------|-------------|
| `npm run dev` | Dev server at http://127.0.0.1:5173/sample-ai-agent-factory/ (client-rendered, no prerender) |
| `npm run build` | Typecheck, client build, SSR build, prerender to `dist/` |
| `npm run preview` | Serve `dist/` locally at the base path; like GitHub Pages, unknown paths get `404.html` with status 404 and `/dir` redirects to `/dir/` |
| `npm run typecheck` | TypeScript for `src/`, the Node-side config, plugins and scripts, and `tests/browser` |
| `npm run lint` | ESLint, zero warnings allowed |
| `npm run audit` | Fail on high-severity findings across production and development dependencies, matching CI |
| `npm run test` | Vitest (jsdom, testing-library, axe) |
| `npm run test:browser` | Playwright gate against `dist/` (see Browser tests) |
| `npm run validate:static` | Fail-closed checks on `dist/` and the source tree |
| `npm run clean` | Remove generated files |

## How the build works

1. `tsc` checks `src/` and the Node-side files.
2. `vite build` writes the client bundle and `dist/index.html` (the template).
3. `vite build --ssr src/entry-server.tsx --outDir dist-ssr` writes a Node bundle exporting `render(url)`.
4. `node scripts/prerender.mjs` enumerates every route from `src/routes.tsx` (`staticPaths()`, which expands `:projectId` from `src/content/data.ts` and includes every entry of `src/content/docs.ts`), renders each one with `react-dom/server`, injects `<title>`, description, canonical, Open Graph, Twitter and sitemap tags into the template, links every CSS file under `dist/assets` in the head (so lazily loaded routes paint styled, with or without JavaScript) and writes `dist/<path>/index.html`. It also writes `dist/404.html` (noindex), `dist/sitemap.xml`, `dist/llms.txt`, redirect stubs for the legacy paths, copies `src/assets/social-card.png` when present and deletes `dist-ssr/`. It exits non-zero if a route renders the not-found page, throws, sets a duplicate title, logs a console warning or is written without one of the emitted stylesheets.

On the client, `src/entry-client.tsx` preloads the lazy route modules for the current URL, then hydrates the prerendered HTML with `createBrowserRouter` (basename from `import.meta.env.BASE_URL`). In the dev server there is no prerendered HTML, so it falls back to `createRoot`.

Legacy hash URLs such as `/#/security` are handled by an inline script in `index.html` that rewrites them to the new paths before the app loads.

## Routing and pages

- `src/routes.tsx` is the single route table. Hub pages are static imports; rendered Markdown pages use route `lazy` so the main bundle stays small.
- `src/paths.ts` holds the canonical route constants (always with a trailing slash) and the legacy redirect map. Use them in `<Link to>`.
- Every page renders exactly one `<PageMeta title description />` (`src/components/PageMeta.tsx`). The prerender reads it for the head tags; the client sets `document.title`.
- `src/components/RouteChange.tsx` scrolls to the top, focuses `<main id="main-content">` and announces the new page title on navigation. After a move to another page it scrolls to the fragment of the address, if there is one.
- A link to a part of the page it is on is a plain `<a href="#id">`, not a `<Link>`: the browser scrolls to it, and the router does not scroll when the path stays the same. `tests/browser/control.spec.ts` checks every prerendered page for a link that names the path of its own page.

## Rendering repository Markdown

Markdown from the sibling project folders is compiled with `@mdx-js/rollup` (`format: 'md'`, `remark-gfm`, `rehype-slug`, `rehype-mdx-import-media`) plus six local plugins in `src/mdx/`:

- `remarkStripLeadingH1AndBadges` drops the first h1 and badge-only paragraphs, turns any externally hosted image into a text link, and closes heading-level gaps.
- `remarkRewriteLinks` turns relative `.md` links that map to a site page into site routes and every other relative link into an absolute GitHub link.
- `remarkToc` assigns GitHub-style heading ids and exports `toc` from the module.
- `remarkDetails` turns `<details><summary>Title</summary>` blocks into a bold paragraph plus the block's Markdown body (raw HTML would otherwise be dropped).
- `remarkTableLabels` names each table's scroll region after the nearest preceding heading (unique per document) so axe landmark rules pass.
- `remarkImageSize` reads each local image's width and height (`image-size`) so the rendered `<img>` reserves its space and fragment links land on the right heading.

Raw HTML in Markdown is dropped (no `rehype-raw`). Compiled modules receive `components={{ pre: CodeBlock, a: SmartLink, img: DocImage, table: ResponsiveTable, th: TableHeaderCell }}`.

### Adding a doc

1. Add an entry to `src/content/docs.ts` (project, slug, `sourcePath`, `route`).
2. Add a matching loader to `src/docs/docModules.ts` (`'path/to/FILE.md': () => import('../../../path/to/FILE.md')`).
3. Run `npm test` (a test asserts the two lists match) and `npm run build`.

Blueprint docs (the Agent Factory Portal guide and its evidence records) are registered in `blueprintDocEntries` of `src/content/docs.ts`. Unlike the READMEs and the Self-Service docs, they are not listed in `isVerbatimMarkdownRoute` (`tests/browser/routes.ts`), so the browser content gate holds them to the site wording rules: add their routes to `STATIC_ROUTES` there, and keep the source files free of the words the gate forbids. The Pages workflow builds the site when a file under `enterprise-agentic-ai-platform-blueprint/docs/` changes, because the content modules quote those files.

The title comes from the file's first h1 at build time via the `virtual:repo-index` module (`src/vite-plugins/repo-index.ts`), which also exposes the workshop notebooks and the Cedar policy files.

## Browser tests

`npm run test:browser` runs the Playwright gate in `tests/browser/` (behaviour, accessibility with axe, content rules) against the prerendered `dist/` on a local `vite preview` server, at 390 px and 1440 px.

```bash
npx playwright install chromium   # once per machine
npm run build                     # the gate tests dist/, so build first
npm run test:browser
```

The preview server listens on port 4173 by default (CI). Set `PREVIEW_PORT=<free port>` when another preview is already running on this machine, for example `PREVIEW_PORT=4182 npm run test:browser`.

## GitHub Pages

The site is built with base path `/sample-ai-agent-factory/`. Before the first deployment, a repository maintainer must select GitHub Actions as the Pages source under Settings, Pages. The workflow intentionally does not enable or modify repository settings.

## Project structure

```
docs-site/
  index.html              Template (default meta, favicon, legacy hash shim)
  scripts/prerender.mjs   Build-time prerender
  scripts/validate_static.py
  src/
    entry-client.tsx      Hydration entry
    entry-server.tsx      render(url) for the prerender
    routes.tsx            Route table and staticPaths()
    paths.ts, nav.ts      Route constants, top navigation
    components/           Layout, PageMeta, RouteChange, ExternalLink, HomeLink, CodeBlock, SmartLink,
                          DocImage, ResponsiveTable, TableHeaderCell, DocPage, Breadcrumbs, PageHeader,
                          SectionNav, StageBadge, FactsTable, SourceLink, Callout, Figure
    content/              Typed content model (data.ts, docs.ts, ...)
    docs/                 MDX loader map
    mdx/                  remark plugins
    vite-plugins/         virtual:repo-index
    pages/<section>/      Page components
    styles/tokens.css     Design tokens and global styles
    styles/print.css      Printing one part of a page
    types/                Ambient declarations (*.md, virtual module, inert, build constants)
```

## Hero background animation

The Home hero band carries an ambient constellation drawn on a `<canvas>`: drifting nodes in the four stage colours, edges that fade with distance, and an occasional pulse travelling along an edge. It is decorative only (`aria-hidden`), capped at 30 fps, makes no network requests and writes no storage.

- **Loading.** `HomePage` passes `backdrop={<HeroBackdrop />}` through `JourneyStory` to `PageHeader`. The backdrop lazily imports `src/components/Constellation.tsx` after first paint, so the prerendered HTML contains only an empty wrapper and the chunk never delays the largest contentful paint.
- **Pause control.** A visible "Pause background" / "Play background" button (bottom-right of the band, `aria-pressed`) satisfies WCAG 2.2.2. The choice lasts for the page session (module scope, not storage). The animation also pauses while the hero is off-screen or the tab is hidden.
- **Reduced motion.** With `prefers-reduced-motion: reduce` the component draws one static frame (`data-motion="static"`) and only animates if the visitor presses "Play background". The hero entrance animation in `PageHeader.module.css` likewise applies only under `prefers-reduced-motion: no-preference`.
- **Disabling.** Remove the `backdrop` prop from the `PageHeader` call in `src/pages/home/HomePage.tsx`; nothing else depends on the component. The pure simulation lives in `src/components/constellation/` and is unit-tested with a seeded PRNG.

### Homepage scroll story

`src/pages/home/JourneyStory.tsx` adds the four-stage Learn → Build → Govern → Scale narrative before the existing project comparison. `StoryScenes.tsx` contains its decorative, token-coloured SVG illustrations. The existing source-backed project tiles, personas, capability stack, support notice and closing CTA remain below it.

- **Native scrolling.** A sticky visual stage updates from each chapter's viewport position. There is no scroll-jacking, no fixed-time animation loop and no route change. Chapter links are normal in-page anchors; project CTAs use React Router links.
- **SSR and no JavaScript.** The intro illustration and every chapter's semantic HTML prerender normally. JavaScript only switches the active illustration and scroll progress. Project content is never fetched.
- **Reduced motion.** The operating-system preference disables scene transitions. A local "Pause story" control is also available on desktop; this is independent of the constellation's existing pause control.
- **Mobile.** The illustration sits above the chapter copy, and the compact progress indicator stays under the site header rather than covering the CTA.
- **Tests.** `tests/browser/journey-story.spec.ts` checks stage activation, anchor behavior, the project handoff, motion preferences and the motion toggle.

### Other motion

- **Scroll reveal and hover lift.** Add `data-reveal` to a block to have it rise into place as it scrolls into view, and `data-lift` to a card or tile for a hover lift with a shadow. Both are defined in `src/styles/tokens.css`. The reveal uses CSS scroll-driven animations behind `@supports (animation-timeline: view())` and moves without fading, so text contrast is identical at every scroll position; browsers without support show content at rest. The lift applies only on pointer devices. Both apply only under `prefers-reduced-motion: no-preference`.
- **Atlas SVG.** `assets/repository-atlas-journey.svg` draws itself on load (hub, project cards, shared-capability links, then each journey line with its arrowhead) through a `<style>` block inside the SVG, so it also animates when embedded with `<img>`. Every rule sits behind `prefers-reduced-motion: no-preference`; the file contains no script.
- **Tests.** `tests/browser/motion.spec.ts` checks the running, paused and static states, the pause control, layout shift, the chunk size budget, and that no keyframe animation runs under reduced motion.

## Design system

Every page is built from a small set of shared primitives in `src/components/`, and every colour comes from a semantic token in `src/styles/tokens.css`. That is what keeps the pages consistent and what makes the dark theme a token remap rather than a second stylesheet.

- **Tokens.** Surfaces and roles (`--color-surface`, `--color-surface-sunken`, `--color-band`, `--color-link`, `--color-accent`, `--color-on-accent`, `--color-focus`, `--focus-ring`, `--color-overlay-hover`), text scale (`--text-xs` to `--text-lg`), `--label-tracking`, `--radius-pill`, `--shadow-card`. The raw palette (`--color-cloud`, `--color-mist`, `--color-midnight`) is for tokens.css only. Three breakpoints: 640, 1024 and 1280 px.
- **Primitives.** `Button` (primary, secondary, ghost; renders a router link, an external link or a button), `Card` (plain, stage accent or tinted; `interactive` adds the hover lift, `reveal` the scroll rise), `SectionHeading` and `Section` (one heading rhythm, left or centred), `ChipNav` (section navigation, jump links, letter navigation), `NumberedSteps` (stage-coloured counters with an optional connector), `StatTile` and `FactStat` (a fact with its source and an optional collapsed caveat), `Sources`, `StageJourney` (the four stages as linked pills), `HeaderGlow` (the static gradient behind every page header), `ViewSwitch` (two or three views of the same content, one at a time).
- **Page headers.** `PageHeader` renders the single dark band per page: `align="center"` on Home, `variant="compact"` on document pages, a `hue` for the glow, and a `backdrop` slot (Home passes the constellation). Every route, including rendered READMEs and the 404 page, uses it, so every page has exactly one h1 inside one dark header.
- **Dark theme.** `tokens.css` sets `color-scheme: light dark` and remaps the semantic tokens under `@media (prefers-color-scheme: dark)`. There is no toggle and nothing is stored: the site follows the operating system. `index.html` carries `color-scheme` and two `theme-color` metas, and `validate_static.py` checks the meta on every prerendered page.
- **Design lint.** `src/styles/designLint.test.ts` scans every CSS module and fails on hex literals, the `white` keyword, `rgba(`, `999px`, raw palette backgrounds and button-like class names outside `Button.module.css`. Run it with `DESIGN_LINT=1 npm test`.
- **Browser structure checks.** `tests/browser/structure.spec.ts` asserts one dark page header with the single h1 on every route, icon plus text in every posture cell, the text alternative behind the Home capability dots, and the doc-page progress bar. The `desktop-dark` and `mobile-dark` Playwright projects run the axe sweep, reflow and structure checks with the OS preference set to dark.
- **Screenshots.** `SCREENSHOTS=1 SHOT_DIR=/tmp/shots npx playwright test screenshots` captures a curated route list in every project (light and dark, desktop and mobile) for review; the files are not a gate and are git-ignored.

## Views of the same content, and the self-check

- **Views.** `ViewSwitch` (`src/components/ViewSwitch.tsx`) is a group of radio buttons and a `:has()` rule that shows the view of the checked option. Every view is in the prerendered page, and the switch works before any script has run. Home uses it for the shared capabilities (by project, by route) and the Security page for the security controls (by project, by layer). The options have `autocomplete="off"`, so that a reload opens on the first view. A view that is not the first is hidden when the page loads: keep an `id` that a link points at out of it.
- **Self-check.** `src/pages/reference/ReadinessCheck.tsx` renders the production readiness self-check from `src/content/readiness.ts`, where every statement names the sourced data it rests on. The ticks live in `src/pages/reference/readinessStore.ts`: module memory read with `useSyncExternalStore`, with no web storage, no cookie and no request. They last while the reader moves between pages of the site (the concept page reads the same store) and are gone after a reload; the form has `autocomplete="off"` so that a browser does not bring them back. Without script nothing can count the ticks, so the stylesheet leaves the result out under `@media (scripting: none)` and a `<noscript>` line says why.
- **Print.** `src/styles/print.css` is the only stylesheet besides `tokens.css` that is not a CSS module, and every rule in it is inside `@media print`. A "Print" button calls `usePrintPart` (`src/components/usePrintPart.ts`) with the id of the part to print. The hook sets `data-print` on the root element to that id until the `afterprint` event, or until the reader leaves the page; while it is set, everything outside the part is left out. Two parts print this way: the self-check (`self-check`) and the sheet of the brief on the concept page (`brief-sheet`).
- **Tests.** `tests/browser/control.spec.ts` checks the switch with and without script, that the ticks are counted, carried to the concept page and gone after a reload, that using the self-check stores nothing and makes no request, the copy with and without a clipboard, and what a print of the self-check leaves out. The accessibility sweep audits the layer view and the self-check with ticks in both colour schemes.

## Adopting with a team

- **Four ways to adopt.** `src/pages/start/AdoptWays.tsx` renders the four ways and the five phases on Get started from `src/content/adoptWays.ts`. The ways and the phases are this site's proposal, and the section says so. The first two ways are documented in the repository and cite it, and the fourth cites the root README for what the samples are not. A phase names no project, states no figure and says nothing commercial; `adoptWays.test.ts` holds all three.
- **Build day.** `src/pages/projects/sections/BuildDay.tsx` renders the build day on the Workshop page from `src/content/buildDay.ts`. The agenda is the Workshop's longest track as `tracks.ts` has it, then Module 5 as the Workshop's guide lists it, then one closing step of this site's own. The list for whoever runs the day is made of facts that `facts.ts` already sources. The guide and the README of the Workshop give different durations for that track, so the section shows both, each in front of its document, and repeats no figure for the shorter tracks.
- **Brief.** `src/pages/concepts/Brief.tsx` renders "The idea on one page" on the concept page from `src/content/brief.ts`. Its rows restate what other content modules and the root README already say. `brief.test.ts` ties each row to where its words come from and pins the sentence that comes out, so a change to the picture, the questions, the routes or the projects is read once more as a line of the brief. The brief carries no figure.
- **The printed brief.** On paper the sheet stands alone, in 10 pt, with every label beside its text and without the links to other pages, and it fits on one sheet of A4 and of Letter. Chromium prints with the light colours when the browser's own colour scheme is dark. A colour scheme that developer tools emulate stays dark in a print, and so does the one of the dark Playwright projects, so the print gates assert no colour.
- **Ways in.** Home has a sixth role card that leads to the brief, and its Learn chapter names the build day. The glossary marks the terms that are this site's own (`onSite` in `src/content/glossary.ts`) and leads from each to the page that uses it. `siteTerms.test.ts` holds these entries, and the three questions of the FAQ, to the pages they lead to.
- **Tests.** `tests/browser/adopting.spec.ts` checks that a link to a part of a page brings that part to the top of the window, with and without script, that a print of the brief leaves out everything but the sheet, that the PDF of it is one sheet at both paper sizes, and that the mark of a print is gone after the print and after a move to another page.

## Validation

Repository fact sources are fail-closed: every `source.quote` in `src/content/` must be a 20-120 character verbatim substring of its cited repository file. When source documentation changes, update both the displayed fact and its quote rather than weakening or removing the provenance test.

Before committing:

```bash
npm run typecheck
npm run lint
npm run test
npm run build
npm run validate:static
npm run audit
```

## Assets

The repository atlas SVG (`assets/repository-atlas-journey.svg`) is served from Vite's `publicDir` (the repository `assets/` folder). Every other image is imported from this repository and bundled.

The picture at the top of the repository README (`readme/site-home.jpg`) is the first screen of the built Home page. It is not part of the site. After a change to that screen, run `npm run build && node scripts/readme-preview.mjs`: the script reads the page from `dist` through a local server, fixes the constellation's seed and reduces motion, so two runs on one build write the same file.
