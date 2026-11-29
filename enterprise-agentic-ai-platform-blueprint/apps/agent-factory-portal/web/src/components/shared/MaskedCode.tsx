// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { maskAccountIds } from './arnDisplay';
import { CopyButton } from './ui';

/**
 * A copyable identifier that can hold an account id anywhere in it: an ARN, a bucket whose name
 * carries one, or the address of a container registry. Every account id in it is masked on
 * screen; the copy button copies the full value.
 */
export default function MaskedCode({ value, copyLabel }: { value: string; copyLabel: string }) {
  return (
    <span className="flex items-center gap-1.5">
      <code className="text-xs font-mono text-slate-700 break-all">{maskAccountIds(value)}</code>
      <CopyButton value={value} label={copyLabel} />
    </span>
  );
}
