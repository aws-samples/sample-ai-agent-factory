// SPDX-License-Identifier: Apache-2.0
// Derived from Agentic Governance Platform (Apache-2.0); modified for the Agent Factory Portal.
import type { CedarEnforcementMode } from '../../api/client';

/** Wording for a tool gateway's Cedar enforcement mode. Pure, so the copy is unit tested. */
export interface EnforcementView {
  ring: string;
  dot: string;
  heading: string;
  body: string;
}

const ENFORCEMENT_VIEW: Record<CedarEnforcementMode, EnforcementView> = {
  none: {
    ring: 'border-slate-200/70',
    dot: 'bg-slate-400',
    heading: 'No policy engine attached',
    body: 'Cedar policies are not evaluated on this gateway. Any caller that IAM authorises can call any of its tools.',
  },
  log_only: {
    ring: 'border-amber-200/80',
    dot: 'bg-amber-500',
    heading: 'Logging only',
    body: 'Policies are evaluated and each decision is logged, but nothing is blocked. Any caller that IAM authorises can still call any tool.',
  },
  enforce: {
    ring: 'border-emerald-200/80',
    dot: 'bg-emerald-500',
    heading: 'Enforcing (default deny)',
    body: 'Only tool calls a policy permits go through. A call no policy covers is blocked.',
  },
};

const MODES: ReadonlyMap<string, CedarEnforcementMode> = new Map(
  (Object.keys(ENFORCEMENT_VIEW) as CedarEnforcementMode[]).map((m) => [m, m]),
);

/** Narrows a wire value to a known mode. Anything else is `null`, never assumed to be enforcing. */
export function toEnforcementMode(raw: string | null | undefined): CedarEnforcementMode | null {
  return MODES.get((raw ?? '').trim().toLowerCase()) ?? null;
}

export const UNKNOWN_ENFORCEMENT_VIEW: EnforcementView = {
  ring: 'border-slate-200/70',
  dot: 'bg-slate-300',
  heading: 'Enforcement mode unknown',
  body: 'The gateway did not report an enforcement mode, so this page cannot say whether policies are applied.',
};

export function enforcementView(raw: string | null | undefined): EnforcementView {
  const mode = toEnforcementMode(raw);
  return mode ? ENFORCEMENT_VIEW[mode] : UNKNOWN_ENFORCEMENT_VIEW;
}

export const ENFORCE_POSTURE_WARNING =
  'Every tool call not covered by a policy below is blocked, for every agent connected ' +
  'to this gateway. A blocked call reaches the agent as a tool error naming the policy id. ' +
  'An empty policy list under enforcement blocks every call.';

/** Extra caution shown only while enforcing. */
export function postureWarning(raw: string | null | undefined): string | null {
  return toEnforcementMode(raw) === 'enforce' ? ENFORCE_POSTURE_WARNING : null;
}

/** Short label for tables and the access graph. */
export function enforcementLabel(raw: string | null | undefined): string {
  return enforcementView(raw).heading;
}

export interface PolicyModeChip {
  label: string;
  cls: string;
  hint: string;
}

export const LOG_ONLY_POLICY_CHIP: PolicyModeChip = {
  label: 'Logs only',
  cls: 'bg-amber-50 text-amber-900',
  hint: 'This policy is evaluated and its decision is logged, but it is not enforced, whatever the mode of the gateway.',
};

export const UNKNOWN_POLICY_MODE_CHIP: PolicyModeChip = {
  label: 'Policy mode not known',
  cls: 'bg-slate-100 text-slate-700',
  hint: 'The API gave a mode for this policy that this portal does not know, so it cannot say whether the policy is enforced.',
};

/**
 * The chip for a policy's own mode. `ACTIVE` is the usual case and adds nothing, as does an
 * API that sends no mode. A word this build does not know is said to be not known, never
 * taken for active.
 */
export function policyModeChip(raw: string | null | undefined): PolicyModeChip | null {
  const mode = (raw ?? '').trim().toUpperCase();
  if (!mode || mode === 'ACTIVE') return null;
  return mode === 'LOG_ONLY' ? LOG_ONLY_POLICY_CHIP : UNKNOWN_POLICY_MODE_CHIP;
}

export interface PolicyEffectChip {
  label: string;
  cls: string;
  /** Said with the chip when the effect is not known: why. */
  hint?: string;
}

export const PERMIT_CHIP: PolicyEffectChip = { label: 'Permit', cls: 'bg-emerald-50 text-emerald-700' };
export const FORBID_CHIP: PolicyEffectChip = { label: 'Forbid', cls: 'bg-rose-50 text-rose-700' };
export const UNKNOWN_EFFECT_CHIP: PolicyEffectChip = {
  label: 'Effect not known',
  cls: 'bg-slate-100 text-slate-700',
  hint: 'The API did not say whether this policy permits or forbids, so the portal does not say either.',
};

/** Said in place of a policy's source when the API sent none. */
export const NO_POLICY_SOURCE = 'The source of this policy was not sent, so it cannot be shown here and its effect is not known.';

/** True when a row carries the text of its policy. */
export function hasPolicySource(cedarText: string | null | undefined): boolean {
  return (cedarText ?? '').trim() !== '';
}

/**
 * The chip for the effect of one policy. `allow` (or Cedar's own `permit`) is a permit, `deny`
 * (or `forbid`) a forbid. Anything else, such as `unknown` for a policy whose statement the
 * API could not read, is said to be not known and is never taken for a permit.
 *
 * A row that says `allow` and carries no source is not known either: an API that judges the
 * effect from the statement says `allow` for a policy whose statement it did not find, which
 * can be a forbid.
 */
export function policyEffectChip(effect: string | null | undefined, cedarText?: string | null): PolicyEffectChip {
  const word = (effect ?? '').trim().toLowerCase();
  if (word === 'deny' || word === 'forbid') return FORBID_CHIP;
  if ((word === 'allow' || word === 'permit') && hasPolicySource(cedarText)) return PERMIT_CHIP;
  return UNKNOWN_EFFECT_CHIP;
}
