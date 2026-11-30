// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0

/**
 * Sentences made from a text the portal did not write: the cause of a failure. The API's own
 * errors are sentences, but an error that is only a status ("Request failed with status code
 * 503"), a list of fields or an error code has no full stop, and would otherwise run into
 * the sentence beside it. Pure, so the wording is unit tested.
 */

/** The end of a sentence: closing punctuation, then any closing quotes or brackets. */
const CLOSED = /[.!?…]["'”’)\]]*$/;

/**
 * A text as a sentence of its own: trimmed, and closed with a full stop when it does not end
 * in one. Nothing gives nothing.
 */
export function asSentence(text: string): string {
  const trimmed = text.trim();
  if (trimmed === '') return '';
  return CLOSED.test(trimmed) ? trimmed : `${trimmed}.`;
}

/**
 * A fixed sentence and, after it, the cause of the failure as a sentence of its own. Without
 * a cause the fixed sentence stands alone.
 */
export function withCause(sentence: string, cause: string | null | undefined): string {
  const why = asSentence(cause ?? '');
  return why === '' ? sentence : `${sentence} ${why}`;
}
