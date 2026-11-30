// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { asSentence } from '../components/shared/sentence';

/**
 * Wording of the page shown when the caller's profile could not be read (`ProfileGate` in
 * `App.tsx`). The page says two things on two lines: why the read failed, and why nothing
 * else is shown. Pure, so the wording is unit tested.
 */
export const PROFILE_GATE_TITLE = 'Your profile could not be read';

/** Why the portal shows nothing without a profile. Always the second line. */
export const PROFILE_GATE_REASON = 'Your role decides what the portal offers you, so nothing is shown until it is known.';

/** Said when the read ended without a profile and without a reason. */
export const NO_PROFILE_CAUSE = 'No data was returned.';

/**
 * The first line of the page: why the read failed, as one sentence. An error that is only a
 * status or a list of fields is closed with a full stop (`asSentence`, which every card that
 * puts a cause beside a sentence of its own uses too).
 */
export function profileGateCause(error: string | null | undefined): string {
  return asSentence((error ?? '').trim() || NO_PROFILE_CAUSE);
}
