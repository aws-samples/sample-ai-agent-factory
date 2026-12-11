// SPDX-License-Identifier: Apache-2.0
// Derived from Agentic Governance Platform (Apache-2.0); modified for the Agent Factory Portal.
import { createContext, useCallback, useContext, useState, useEffect, type ReactNode } from 'react';
import { ApiRequestError, userApi } from '../api/client';
import type { CurrentUser } from '../api/client';
import { profileRetryDelay } from './profileRetry';

interface UserContextType {
  /**
   * The caller as the back end sees them, or null while loading or when the read failed.
   * Below the profile gate in `App.tsx` it is never null.
   */
  user: CurrentUser | null;
  /** True until the profile is known or the read has failed for good, quiet re-reads included. */
  isLoading: boolean;
  /** Why the read failed, in the API's words when it sent some. Null while loading. */
  error: string | null;
  /** Reads the profile again from the start, with the quiet re-reads. */
  reload: () => void;
}

const UserContext = createContext<UserContextType | undefined>(undefined);

export function UserProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<CurrentUser | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  // One read per value. `attempt` counts the quiet re-reads made since the last asked-for read.
  const [read, setRead] = useState({ nonce: 0, attempt: 0 });

  useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    userApi
      .getCurrentUser()
      .then((info) => {
        if (cancelled) return;
        setUser(info);
        setError(null);
        setIsLoading(false);
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        const delay = profileRetryDelay(read.attempt, err instanceof ApiRequestError ? err.status : undefined);
        if (delay !== null) {
          // Still loading: nothing is said until the quiet re-reads are used up.
          timer = setTimeout(() => setRead({ nonce: read.nonce + 1, attempt: read.attempt + 1 }), delay);
          return;
        }
        setUser(null);
        setError(err instanceof Error && err.message ? err.message : 'Failed to load your profile.');
        setIsLoading(false);
      });
    return () => {
      cancelled = true;
      if (timer !== undefined) clearTimeout(timer);
    };
  }, [read]);

  const reload = useCallback(() => {
    setError(null);
    setIsLoading(true);
    setRead((current) => ({ nonce: current.nonce + 1, attempt: 0 }));
  }, []);

  return <UserContext.Provider value={{ user, isLoading, error, reload }}>{children}</UserContext.Provider>;
}

export function useUser() {
  const context = useContext(UserContext);
  if (context === undefined) {
    throw new Error('useUser must be used within a UserProvider');
  }
  return context;
}
