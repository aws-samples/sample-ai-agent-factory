// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import client, { agentsApi, isRouteNotServed, type Agent } from './client';
import type { ReadScope } from '../types';

/** Names, account/tenant labels and containment used by selectors and enrichment tables. */
export type AgentContext = Pick<Agent, 'id' | 'name' | 'tenant_id' | 'account_id' | 'account_alias' | 'agent_arn' | 'flags'>;

interface ContextPage {
  items: AgentContext[];
  next_after: string | null;
  read_scope: ReadScope;
}

/** Each continuation obtains a fresh authorized response. Never combine two different scopes. */
export async function readAgentContexts(signal?: AbortSignal): Promise<AgentContext[]> {
  const result: AgentContext[] = [];
  let after: string | null = null;
  let scope: string | undefined;
  do {
    let page: ContextPage;
    try {
      page = (await client.get<ContextPage>('/fleet/agent-contexts', { params: { after: after ?? '' }, signal })).data;
    } catch (error) {
      if (after === null && isRouteNotServed(error)) return agentsApi.list();
      throw error;
    }
    const currentScope = JSON.stringify([page.read_scope.mode, page.read_scope.tenants]);
    if (scope !== undefined && scope !== currentScope) throw new Error('Your inventory access changed. Reload this view.');
    scope = currentScope;
    if (page.next_after !== null && (!page.items.length || page.items.at(-1)?.id !== page.next_after || page.next_after <= (after ?? ''))) {
      throw new Error('The inventory did not return a valid next page.');
    }
    result.push(...page.items);
    after = page.next_after;
  } while (after !== null);
  return result;
}
