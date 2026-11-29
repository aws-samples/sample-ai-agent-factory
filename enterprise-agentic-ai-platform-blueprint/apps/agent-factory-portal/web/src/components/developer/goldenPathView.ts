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

const VERSION_STATUS: Record<string, Chip> = {
  supported: { label: 'Supported', cls: 'bg-emerald-50 text-emerald-800', hint: 'This version is supported.' },
  deprecated: {
    label: 'Deprecated',
    cls: 'bg-amber-50 text-amber-900',
    hint: 'Still supported, and marked for replacement: plan the move to a newer version.',
  },
  unsupported: { label: 'Unsupported', cls: 'bg-rose-50 text-rose-800', hint: 'The end of support has passed.' },
};

export const UNKNOWN_SUPPORT: Chip = { label: 'Support not known', cls: UNKNOWN_CLS, hint: 'The catalog gave a status this portal does not know.' };

/** The chip of one catalog version. */
export function versionStatusChip(status: string | null | undefined): Chip {
  return VERSION_STATUS[(status ?? '').trim().toLowerCase()] ?? UNKNOWN_SUPPORT;
}

const SUPPORT_CLASS: Record<string, Chip> = {
  supported: { label: 'Supported version', cls: 'bg-emerald-50 text-emerald-800', hint: 'The declared golden-path version is supported.' },
  deprecated: {
    label: 'Deprecated version',
    cls: 'bg-amber-50 text-amber-900',
    hint: 'The declared golden-path version is still supported and marked for replacement.',
  },
  unsupported: { label: 'Unsupported version', cls: 'bg-rose-50 text-rose-800', hint: 'The end of support of the declared golden-path version has passed.' },
  not_in_catalog: {
    label: 'Not in the catalog',
    cls: UNKNOWN_CLS,
    hint: 'The registration declares a golden path or a version the catalog does not list.',
  },
  not_declared: { label: 'No golden path declared', cls: UNKNOWN_CLS, hint: 'The agent has no registration, or its registration declares no golden path.' },
};

export const SUPPORT_CLASSES = ['supported', 'deprecated', 'unsupported', 'not_in_catalog', 'not_declared'] as const;

/**
 * The chip of an agent's support class. Null when the API sent none (an API without the
 * catalog): nothing is shown then, instead of a guess.
 */
export function supportClassChip(support: string | null | undefined): Chip | null {
  const key = (support ?? '').trim().toLowerCase();
  if (!key) return null;
  return SUPPORT_CLASS[key] ?? UNKNOWN_SUPPORT;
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
  /** One row per class with its count, classes with no agent included. */
  classes: { key: string; label: string; count: number }[];
}

/** The adoption figures with their denominators in words. */
export function adoptionView(adoption: GoldenPathAdoption | null | undefined): AdoptionView | null {
  if (!adoption) return null;
  const total = count(adoption.agents_total);
  const byClass = adoption.by_class ?? {};
  const classes = SUPPORT_CLASSES.map((key) => ({ key, label: SUPPORT_CLASS[key].label, count: count(byClass[key]) }));
  const declared = total - count(byClass.not_declared);
  const onSupported =
    typeof adoption.on_supported_version === 'number' ? count(adoption.on_supported_version) : count(byClass.supported) + count(byClass.deprecated);
  const ofAll = formatPct(adoption.share_of_all_pct);
  const ofDeclared = formatPct(adoption.share_of_declared_pct);
  return {
    tiles: [
      {
        heading: 'On a supported version, of all agents',
        figure: total === 0 ? 'No agents' : (ofAll ?? 'Not available'),
        basis: total === 0 ? 'There is no agent in the inventory to count.' : `${onSupported} of ${agentsWord(total)} in the inventory. Deprecated versions count as supported.`,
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

/** True for a version a new agent may start from: anything the catalog does not call unsupported. */
export function isSelectableVersion(version: Pick<GoldenPathVersion, 'status'>): boolean {
  return (version.status ?? '').trim().toLowerCase() !== 'unsupported';
}

/** The version a form offers first: the latest selectable one, else the first selectable one. */
export function defaultVersion(path: GoldenPath | null | undefined): string {
  const selectable = (path?.versions ?? []).filter(isSelectableVersion);
  return (selectable.find((v) => v.latest) ?? selectable[0])?.version ?? '';
}

/** The label of a version in a select. */
export function versionOptionLabel(version: GoldenPathVersion): string {
  const chip = versionStatusChip(version.status);
  return `${version.version} (${chip.label.toLowerCase()}${version.latest ? ', latest' : ''})`;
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
