// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { useUser } from '../../contexts/UserContext';
import { scopeNotice } from './readScope';

/**
 * Says once, above every page, that the caller is shown only some tenants, and which. Rendered
 * for a caller whose `/users/me` says `read_scope.mode` is `tenants`; a fleet reader, and a
 * caller of an API that does not scope reads, sees nothing here.
 *
 * It is information, not a failure: the lists below are complete for the tenants named.
 */
export default function ScopeNotice() {
  const { user } = useUser();
  const notice = scopeNotice(user);
  if (!notice) return null;
  return (
    <div className="shrink-0 relative px-6 pt-4">
      <p
        role="note"
        aria-label="What you are shown"
        className={`max-w-7xl mx-auto text-sm rounded-lg border px-3.5 py-2 ${
          notice.empty ? 'text-amber-900 bg-amber-50 border-amber-200' : 'text-slate-800 bg-sky-50 border-sky-200'
        }`}
      >
        {notice.text}
      </p>
    </div>
  );
}
