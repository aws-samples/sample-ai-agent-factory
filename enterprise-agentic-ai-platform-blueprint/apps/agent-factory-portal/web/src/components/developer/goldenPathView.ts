// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import type { GoldenPath, GoldenPathAdoption, GoldenPathCatalog, GoldenPathVersion } from '../../api/client';

/**
 * Wording for the golden-path catalog: a version's support status, an agent's support class
 * and the adoption figures. Pure, so every state is unit tested. A word this build does not
 * know is shown as not known, never as supported.
 */
export interface Chip {
  label: string;
  cls: string;
  hint: string;
}

const UNKNOWN_CLS = 'bg-slate-100 text-slate-700';

/**
 * The API's word for a version the catalog announces for a later day, and for an agent whose
 * registration declares such a version. It is a status of a version (`status`) and a class of
 * an agent (`golden_path_support`, `by_class`). Both read "Not yet released".
 */
export const NOT_RELEASED = 'not_released';
export const NOT_YET_RELEASED_LABEL = 'Not yet released';

/** A status or class word as a key: trimmed and in lower case. */
function word(raw: string | null | undefined): string {
  return (raw ?? '').trim().toLowerCase();
}

/** A lookup that reads only the map's own keys: a word such as `constructor` finds nothing. */
function own<T>(map: Record<string, T>, key: string): T | undefined {
  return Object.prototype.hasOwnProperty.call(map, key) ? map[key] : undefined;
}

const VERSION_STATUS: Record<string, Chip> = {
  supported: { label: 'Supported', cls: 'bg-emerald-50 text-emerald-800', hint: 'This version is supported.' },
  deprecated: {
    label: 'Deprecated',
    cls: 'bg-amber-50 text-amber-900',
    hint: 'Still supported, and marked for replacement: plan the move to a newer version.',
  },
  unsupported: { label: 'Unsupported', cls: 'bg-rose-50 text-rose-800', hint: 'The end of support has passed.' },
  // Neutral, not green: the version is listed and is not there yet.
  [NOT_RELEASED]: {
    label: NOT_YET_RELEASED_LABEL,
    cls: UNKNOWN_CLS,
    hint: 'The catalog announces this version. A new agent cannot start from it before then.',
  },
};

export const UNKNOWN_SUPPORT: Chip = { label: 'Support not known', cls: UNKNOWN_CLS, hint: 'The catalog gave a status this portal does not know.' };

/** The chip of one catalog version. */
export function versionStatusChip(status: string | null | undefined): Chip {
  return own(VERSION_STATUS, word(status)) ?? UNKNOWN_SUPPORT;
}

const SUPPORT_CLASS: Record<string, Chip> = {
  supported: { label: 'Supported version', cls: 'bg-emerald-50 text-emerald-800', hint: 'The declared golden-path version is supported.' },
  deprecated: {
    label: 'Deprecated version',
    cls: 'bg-amber-50 text-amber-900',
    hint: 'The declared golden-path version is still supported and marked for replacement.',
  },
  unsupported: { label: 'Unsupported version', cls: 'bg-rose-50 text-rose-800', hint: 'The end of support of the declared golden-path version has passed.' },
  [NOT_RELEASED]: {
    label: NOT_YET_RELEASED_LABEL,
    cls: UNKNOWN_CLS,
    hint: 'The registration declares a golden-path version that the catalog announces for a later day. It is not counted as on a supported version.',
  },
  not_in_catalog: {
    label: 'Not in the catalog',
    cls: UNKNOWN_CLS,
    hint: 'The registration declares a golden path or a version the catalog does not list.',
  },
  not_declared: { label: 'No golden path declared', cls: UNKNOWN_CLS, hint: 'The agent has no registration, or its registration declares no golden path.' },
};

/** The classes of an agent, in the order the API reports them. */
export const SUPPORT_CLASSES = ['supported', 'deprecated', 'unsupported', NOT_RELEASED, 'not_in_catalog', 'not_declared'] as const;

/**
 * The chip of an agent's support class. Null when the API sent none (an API without the
 * catalog): nothing is shown then, instead of a guess.
 */
export function supportClassChip(support: string | null | undefined): Chip | null {
  const key = word(support);
  if (!key) return null;
  return own(SUPPORT_CLASS, key) ?? UNKNOWN_SUPPORT;
}

/** The words of the basis every adoption figure stands on. */
export const DECLARED_BASIS_NOTE =
  'Counted from what each registration declares. It is not verified against the image that is deployed.';

export const UNKNOWN_BASIS_NOTE = 'The API did not say in a way this portal knows what these counts are based on.';

/**
 * The footnote under the adoption figures. `declared` is the only basis there is; an API that
 * names none means the same. Another word is not explained away as "declared".
 */
export function basisNote(basis: string | null | undefined): string {
  const word = (basis ?? '').trim().toLowerCase();
  return !word || word === 'declared' ? DECLARED_BASIS_NOTE : UNKNOWN_BASIS_NOTE;
}

export const NO_END_OF_SUPPORT = 'No end of support published';

/** When support of a version ends, in words. A missing date is said, never shown as a date. */
export function endOfSupportText(version: Pick<GoldenPathVersion, 'supported_until' | 'status' | 'days_left'>): string {
  const until = (version.supported_until ?? '').trim();
  if (!until) return NO_END_OF_SUPPORT;
  if ((version.status ?? '').toLowerCase() === 'unsupported') return `Support ended on ${until}`;
  const days = version.days_left;
  if (typeof days === 'number' && Number.isFinite(days) && days >= 0) {
    return `Supported until ${until} (${days === 1 ? '1 day' : `${days} days`} left)`;
  }
  return `Supported until ${until}`;
}

/** A percentage with at most one decimal. Null, undefined or not a number is null: the caller says why. */
export function formatPct(value: number | null | undefined): string | null {
  if (typeof value !== 'number' || !Number.isFinite(value)) return null;
  return `${Math.round(value * 10) / 10}%`;
}

function count(value: unknown): number {
  return typeof value === 'number' && Number.isFinite(value) && value > 0 ? Math.floor(value) : 0;
}

function agentsWord(n: number): string {
  return n === 1 ? '1 agent' : `${n} agents`;
}

export interface AdoptionTile {
  heading: string;
  /** The figure, or words when there is none. Never 0% for "no agent". */
  figure: string;
  /** What the figure is a share of, in words. */
  basis: string;
}

export interface AdoptionView {
  tiles: AdoptionTile[];
  /**
   * One row per class with its count, classes with no agent included. The class of agents on
   * a version that is not yet released has a row when the API names that class: an API that
   * does not know it has not counted such agents apart, so no count of them is shown. When
   * the API counts agents in a class this build does not know, one more row holds them, so
   * that the rows still account for every agent.
   */
  classes: { key: string; label: string; count: number }[];
}

/** The key of the row for agents in classes this build does not know. Not a class the API sends. */
export const OTHER_CLASSES_KEY = 'other_classes';

/** Said after the first figure's denominator when agents declare a version that is not yet released. */
export const NOT_RELEASED_NOT_COUNTED = 'A version that is not yet released does not.';

/** The adoption figures with their denominators in words. */
export function adoptionView(adoption: GoldenPathAdoption | null | undefined): AdoptionView | null {
  if (!adoption) return null;
  const total = count(adoption.agents_total);
  const byClass = adoption.by_class ?? {};
  const named = (key: string) => Object.prototype.hasOwnProperty.call(byClass, key);
  const classes: AdoptionView['classes'] = SUPPORT_CLASSES.filter((key) => key !== NOT_RELEASED || named(key)).map((key) => ({
    key,
    label: SUPPORT_CLASS[key].label,
    count: named(key) ? count(byClass[key]) : 0,
  }));
  const known: readonly string[] = SUPPORT_CLASSES;
  const elsewhere = Object.entries(byClass).reduce((n, [key, value]) => (known.includes(key) ? n : n + count(value)), 0);
  if (elsewhere > 0) classes.push({ key: OTHER_CLASSES_KEY, label: UNKNOWN_SUPPORT.label, count: elsewhere });
  const declared = total - count(byClass.not_declared);
  const onSupported =
    typeof adoption.on_supported_version === 'number' ? count(adoption.on_supported_version) : count(byClass.supported) + count(byClass.deprecated);
  const ofAll = formatPct(adoption.share_of_all_pct);
  const ofDeclared = formatPct(adoption.share_of_declared_pct);
  // Agents on an announced version are in neither share's numerator, and the page says so when there are some.
  const notReleased = named(NOT_RELEASED) && count(byClass[NOT_RELEASED]) > 0 ? ` ${NOT_RELEASED_NOT_COUNTED}` : '';
  return {
    tiles: [
      {
        heading: 'On a supported version, of all agents',
        figure: total === 0 ? 'No agents' : (ofAll ?? 'Not available'),
        basis:
          total === 0
            ? 'There is no agent in the inventory to count.'
            : `${onSupported} of ${agentsWord(total)} in the inventory. Deprecated versions count as supported.${notReleased}`,
      },
      {
        heading: 'On a supported version, of agents that declare a golden path',
        figure: declared <= 0 ? 'None declared' : (ofDeclared ?? 'Not available'),
        basis:
          declared <= 0
            ? 'No agent declares a golden path, so there is nothing to take a share of.'
            : `${onSupported} of ${agentsWord(declared)} whose registration declares a golden path.`,
      },
    ],
    classes,
  };
}

/** The catalog path with this name, or null. Names are compared exactly. */
export function findPath(catalog: Pick<GoldenPathCatalog, 'paths'> | null | undefined, name: string): GoldenPath | null {
  return (catalog?.paths ?? []).find((p) => p.name === name) ?? null;
}

export function findVersion(path: GoldenPath | null | undefined, version: string): GoldenPathVersion | null {
  return (path?.versions ?? []).find((v) => v.version === version) ?? null;
}

const DAY = /^\d{4}-\d{2}-\d{2}$/;

/**
 * The day a catalog speaks of, as `YYYY-MM-DD` in UTC: the day the API made its answer, which
 * is the day it worked the statuses out for. Without a readable `generated_at` it is the day
 * of the clock given.
 */
export function catalogDay(catalog: Pick<GoldenPathCatalog, 'generated_at'> | null | undefined, now: Date = new Date()): string {
  const stamped = (catalog?.generated_at ?? '').trim().slice(0, 10);
  return DAY.test(stamped) ? stamped : now.toISOString().slice(0, 10);
}

/**
 * False for a version that is announced and not there yet: one the API gives the status
 * `not_released`, or one whose release date is after `today`. Either is enough. The API's
 * word decides for an API that sends it, and the date still decides against an API that
 * calls such a version supported. The release day itself counts as released. A version with
 * another status and without a readable release date counts as released, since nothing says
 * otherwise.
 */
export function isReleased(version: Pick<GoldenPathVersion, 'released'> & { status?: string | null }, today: string): boolean {
  if (word(version.status) === NOT_RELEASED) return false;
  const released = (version.released ?? '').trim();
  return !DAY.test(released) || released <= today;
}

/** The chip of a version that is announced and not yet released. The hint names the date. */
export function notYetReleasedChip(released: string | null | undefined): Chip {
  const date = (released ?? '').trim();
  return {
    label: NOT_YET_RELEASED_LABEL,
    cls: UNKNOWN_CLS,
    hint: `The catalog announces this version${date ? ` for ${date}` : ''}. A new agent cannot start from it before then.`,
  };
}

/** The chip of one catalog version on a given day: not yet released, else its support status. */
export function versionChip(version: Pick<GoldenPathVersion, 'status' | 'released'>, today: string): Chip {
  return isReleased(version, today) ? versionStatusChip(version.status) : notYetReleasedChip(version.released);
}

/** The release date of a version for display: the date, said to be ahead when it is, or words when there is none. */
export function releasedText(version: Pick<GoldenPathVersion, 'released'> & { status?: string | null }, today: string): string {
  const date = (version.released ?? '').trim();
  if (!date) return 'Not published';
  return isReleased(version, today) ? date : `Announced for ${date}`;
}

/**
 * True for a version a new agent may start from: one that is released and that the catalog
 * does not call unsupported.
 */
export function isSelectableVersion(version: Pick<GoldenPathVersion, 'status' | 'released'>, today: string): boolean {
  return (version.status ?? '').trim().toLowerCase() !== 'unsupported' && isReleased(version, today);
}

/** Of the versions given, the one released last; of two released on the same day, the one listed later. Null when none has a date. */
function releasedLast(versions: readonly GoldenPathVersion[]): GoldenPathVersion | null {
  let best: GoldenPathVersion | null = null;
  let bestDay = '';
  for (const version of versions) {
    const day = (version.released ?? '').trim();
    if (!DAY.test(day)) continue;
    if (best === null || day >= bestDay) {
      best = version;
      bestDay = day;
    }
  }
  return best;
}

/**
 * The version of a path that the page calls "Latest": the one the API flags. A version that
 * is not released yet is never it. When the API flags such a version (an API that does not
 * look at the release date), the label goes to the released version that was released last.
 * Null when the API flags none.
 */
export function latestVersion(path: GoldenPath | null | undefined, today: string): string | null {
  const versions = path?.versions ?? [];
  const flagged = versions.find((v) => v.latest);
  if (!flagged) return null;
  if (isReleased(flagged, today)) return flagged.version;
  return releasedLast(versions.filter((v) => isReleased(v, today)))?.version ?? null;
}

/**
 * The version a form offers first: the latest when a new agent may start from it, else the
 * selectable version released last, else the first selectable one. Never a version that is not
 * released yet, and never an unsupported one.
 */
export function defaultVersion(path: GoldenPath | null | undefined, today: string): string {
  const selectable = (path?.versions ?? []).filter((v) => isSelectableVersion(v, today));
  const latest = latestVersion(path, today);
  return (selectable.find((v) => v.version === latest) ?? releasedLast(selectable) ?? selectable[0])?.version ?? '';
}

export interface VersionOption {
  version: string;
  /** The text of the version in a select: the version, its status and whether it is the latest. */
  label: string;
  /** The chip of the version in the catalog table. */
  chip: Chip;
  /** True for the one version the page calls "Latest". */
  latest: boolean;
  /** True for a version a new agent may start from. */
  selectable: boolean;
}

/** The versions of a path as a page shows them on a given day, in the catalog's order. */
export function versionOptions(path: GoldenPath | null | undefined, today: string): VersionOption[] {
  const latest = latestVersion(path, today);
  return (path?.versions ?? []).map((version) => {
    const chip = versionChip(version, today);
    const isLatest = latest !== null && version.version === latest;
    return {
      version: version.version,
      label: `${version.version} (${chip.label.toLowerCase()}${isLatest ? ', latest' : ''})`,
      chip,
      latest: isLatest,
      selectable: isSelectableVersion(version, today),
    };
  });
}

/** Why a listed version cannot be chosen for a new agent, as the sentence a form shows. Null when it can. */
export function unselectableReason(version: Pick<GoldenPathVersion, 'status' | 'released'>, today: string): string | null {
  if (isSelectableVersion(version, today)) return null;
  return isReleased(version, today)
    ? 'This version is no longer supported. Choose a supported version.'
    : 'This version is not released yet. Choose a released version.';
}

/** The value of the "Other" entry of the two selects. Not a legal golden-path name or version. */
export const OTHER_CHOICE = '__other__';
export const OTHER_LABEL = 'Other (not in the catalog)';

export interface GoldenPathChoice {
  /** `none`: nothing declared. `catalog`: a listed path. `other`: free text. */
  path: 'none' | 'catalog' | 'other';
  /** `catalog`: a listed version of the listed path. `other`: free text. */
  version: 'catalog' | 'other';
}

/**
 * How a stored golden path maps onto the two selects, so that a record that names something
 * the catalog does not list stays editable as free text and is never rewritten.
 */
export function goldenPathChoice(name: string, version: string, catalog: Pick<GoldenPathCatalog, 'paths'> | null | undefined): GoldenPathChoice {
  const n = name.trim();
  const v = version.trim();
  if (!n && !v) return { path: 'none', version: 'catalog' };
  const path = findPath(catalog, n);
  if (!path) return { path: 'other', version: 'other' };
  return { path: 'catalog', version: !v || findVersion(path, v) ? 'catalog' : 'other' };
}

/**
 * The chip the agents list adds for a declared version that needs attention: deprecated or
 * past its end of support. Every other class, and an API that sent none, adds nothing there.
 */
export function goldenPathAttentionChip(support: string | null | undefined): Chip | null {
  const key = (support ?? '').trim().toLowerCase();
  if (key === 'unsupported') return { label: 'Unsupported golden path', cls: SUPPORT_CLASS.unsupported.cls, hint: SUPPORT_CLASS.unsupported.hint };
  if (key === 'deprecated') return { label: 'Deprecated golden path', cls: SUPPORT_CLASS.deprecated.cls, hint: SUPPORT_CLASS.deprecated.hint };
  return null;
}

export interface GoldenPathLine {
  /** `name version` as declared, or null when the registration declares none. */
  declared: string | null;
  chip: Chip | null;
}

/**
 * The golden-path field of an agent's page. Null when there is nothing to say: no golden path
 * declared and no support class sent, which is every agent on an API without the catalog.
 */
export function goldenPathLine(agent: {
  governance?: { golden_path?: { name?: string; version?: string } | null } | null;
  golden_path_support?: string | null;
}): GoldenPathLine | null {
  const declared = agent.governance?.golden_path;
  const name = (declared?.name ?? '').trim();
  const version = (declared?.version ?? '').trim();
  const chip = supportClassChip(agent.golden_path_support);
  if (!name && !version && !chip) return null;
  return { declared: name || version ? [name, version].filter(Boolean).join(' ') : null, chip };
}
