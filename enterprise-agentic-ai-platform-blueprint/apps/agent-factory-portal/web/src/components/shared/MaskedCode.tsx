// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { maskAccountIds } from './arnDisplay';
import { CopyButton } from './ui';

/**
 * A copyable identifier that can hold an account id anywhere in it: an ARN, a bucket whose name
 * carries one, or the address of a container registry. Every account id in it is masked on
 * screen; the copy button copies the full value.
 *
 * `mask` replaces the default rule for a value that has a form of its own, where a run of
 * twelve digits is not always an account id (the digest of a container image).
 */
export default function MaskedCode({ value, copyLabel, mask = maskAccountIds }: { value: string; copyLabel: string; mask?: (value: string) => string }) {
  return (
    <span className="flex items-center gap-1.5">
      <code className="text-xs font-mono text-slate-700 break-all">{mask(value)}</code>
      <CopyButton value={value} label={copyLabel} />
    </span>
  );
}
