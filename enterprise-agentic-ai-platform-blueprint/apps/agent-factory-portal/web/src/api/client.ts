// SPDX-License-Identifier: Apache-2.0
// Derived from Agentic Governance Platform (Apache-2.0); modified for the Agent Factory Portal.
import axios, { AxiosError, type InternalAxiosRequestConfig } from 'axios';
import {
  AUTH_401_COUNT_KEY,
  AUTH_401_HALT_MESSAGE,
  AUTH_401_RELOAD_MESSAGE,
  clearsAuth401Suspicion,
  coalesceAsync,
  countAfter401,
  decide401,
  endAuth401Incident,
  readAttempts,
  safeStorage,
} from './authRetry';
import { PROFILE_PATH, callerKeyOf, isProfileRequest, withoutCallerKey } from './callerKey';
import { gatewayErrorMessage, isGatewayForbidden } from './gatewayErrors';
import { CALLER_HEADER, isSameOriginTarget } from '../auth/callerSubject';
import { currentBearerToken } from '../auth/tokenBroker';
import type {
  ApiError,
  ApiValidationErrorItem,
  GuardrailTemplate,
  ObservabilitySettings,
  ReadScope,
  AgentMetrics,
  ScopeMetrics,
  TraceRow,
} from '../types';

/**
 * Typed client for the Agent Factory Portal API.
 *
 * Milestone 1 is read-only: every call in this module is a GET. The full list, with the
 * response type of each endpoint, is in `API_CONTRACT.md`.
 *
 * Paths are relative to `apiBaseUrl` from the runtime configuration, which already ends in
 * `/api/v1`.
 */
const client = axios.create({
  // Set by `configureApiClient` before the first request. The default keeps tests and a
  // same-origin deployment working without configuration.
  baseURL: '/api/v1',
  headers: { Accept: 'application/json' },
});

/**
 * The caller key the API handed out with the profile (`caller_key` of `GET /users/me`), or
 * null when it sent none: an API reached directly, or an older API. It is held here, in
 * memory, and nowhere else. It is never written to storage, so a reload reads it again, and
 * it is not part of the profile the pages are given.
 */
let callerKey: string | null = null;

/**
 * Points the client at the API named by the runtime configuration. A caller key held from
 * before is dropped: a key belongs to the API that issued it.
 */
export function configureApiClient(apiBaseUrl: string): void {
  client.defaults.baseURL = apiBaseUrl;
  callerKey = null;
}

type RetriableConfig = InternalAxiosRequestConfig & {
  /** Set on the one repeat after a 401, which carries a force-refreshed token. */
  _forceRefreshRetried?: boolean;
  /** Set on the one repeat after the gateway refused the caller key, which carries the key read again. */
  _callerKeyRetried?: boolean;
};

const ABSOLUTE_URL = /^([a-z][a-z\d+\-.]*:)?\/\//i;

/**
 * Whether a request is one that carries the caller key: any request to a same-origin API (see
 * `isSameOriginTarget`) except the profile read, whose answer is where the key comes from.
 */
function takesCallerKey(config: InternalAxiosRequestConfig): boolean {
  if (isProfileRequest(config.method, config.url)) return false;
  const target = config.url && ABSOLUTE_URL.test(config.url) ? config.url : (config.baseURL ?? client.defaults.baseURL);
  const pageOrigin = typeof window !== 'undefined' ? window.location?.origin : undefined;
  return isSameOriginTarget(target, pageOrigin);
}

/** The caller key a request went out with, or null when it carried none. */
function sentCallerKey(config: InternalAxiosRequestConfig): string | null {
  const value: unknown = config.headers.get(CALLER_HEADER);
  return typeof value === 'string' && value !== '' ? value : null;
}

/**
 * Sets or removes `X-Portal-Caller`, so that a request carries the key held now or no such
 * header at all. The key goes out only next to a bearer token and only on a request that
 * takes it. The header never carries anything else: not the token's subject, not an email.
 *
 * Without a key no header is sent. An API that does not hand out keys does not ask for one.
 */
function setCallerHeader(config: InternalAxiosRequestConfig): void {
  // Only this function writes the header. Whatever a request carried under that name, in any
  // spelling, is taken off first: a repeat carries the header of the request it repeats.
  for (const name of Object.keys(config.headers)) {
    if (name.toLowerCase() === CALLER_HEADER.toLowerCase()) delete config.headers[name];
  }
  if (callerKey !== null && config.headers.has('Authorization') && takesCallerKey(config)) {
    config.headers.set(CALLER_HEADER, callerKey);
  }
}

/**
 * How many reloads a 401 had caused before this page load: the stored count, read once, when
 * the page load sends its first request, and not again. 1 means that this page load is the
 * one reload of an incident, so a 401 that survives here is reported and the page is not
 * reloaded a second time.
 *
 * It is read at the first request and kept, because the stored count can be removed while
 * the page load runs: a request of another route that succeeds removes it. Read at the
 * moment of the 401, the count would then be gone, and a page on which one route answers 401
 * while another answers would reload without end.
 *
 * By the first request the sign-in provider has had its say: no request is sent before a
 * session is known, and a sign-in that this page load completed has removed the count by then.
 */
let attemptsAtStart: number | null = null;

function attemptsBeforeThisLoad(): number {
  attemptsAtStart ??= readAttempts(safeStorage.read(AUTH_401_COUNT_KEY));
  return attemptsAtStart;
}

client.interceptors.request.use(async (config: RetriableConfig) => {
  attemptsBeforeThisLoad();
  // A repeat after a 401 already carries the force-refreshed token; do not replace it with a cached one.
  if (!config._forceRefreshRetried) {
    const token = await currentBearerToken();
    if (token) config.headers.Authorization = `Bearer ${token}`;
  }
  // Every send, a repeat included, takes the key held at that moment.
  setCallerHeader(config);
  return config;
});

/**
 * The 401 decision for this page load. A page usually fires several requests at once, so the
 * first 401 decides and the rest of the burst reuse its answer instead of each reading a
 * counter a sibling has just written. It stands until the page is loaded again: a page load
 * reloads for a 401 once at most, and one that has reported a 401 does not reload later.
 */
let latched401: 'reload' | 'halt' | null = null;

/**
 * Turns an error `detail` into readable text: a string passes through, a validation list is
 * joined as `field: message`, anything else falls back to the given message.
 */
export function formatApiErrorDetail(
  detail: ApiError['detail'] | undefined,
  fallback: string,
): string {
  if (typeof detail === 'string' && detail.length > 0) return detail;
  if (Array.isArray(detail) && detail.length > 0) {
    return detail
      .map((item: ApiValidationErrorItem) => {
        const field = item.loc?.filter((p) => p !== 'body').pop();
        return field ? `${field}: ${item.msg}` : item.msg;
      })
      .join('; ');
  }
  return fallback;
}

/** Thrown for a non-2xx response, so callers can tell "not found" from other failures. */
export class ApiRequestError extends Error {
  readonly status: number | undefined;
  /** The `detail` of the error body as sent, for callers that map validation errors to fields. */
  readonly detail: ApiError['detail'] | undefined;
  /** The whole error body, for callers that read fields beyond `detail`. */
  readonly body: unknown;
  constructor(message: string, status: number | undefined, detail?: ApiError['detail'], body?: unknown) {
    super(message);
    this.name = 'ApiRequestError';
    this.status = status;
    this.detail = detail;
    this.body = body;
  }
}

export function isNotFound(err: unknown): boolean {
  return err instanceof ApiRequestError && err.status === 404;
}

/** The `detail` of the 404 the API's framework gives for a path it has no route for. */
export const ROUTE_NOT_FOUND_DETAIL = 'Not Found';

/**
 * True for a 404 that says the API does not serve the route, which is how an older API answers
 * a read it does not have: the framework's own `{"detail": "Not Found"}`, or a 404 with no
 * sentence at all (a gateway or a proxy in front of the API). A 404 that carries a sentence of
 * the API's own, such as "Agent not found", is about the item that was asked for. It is not
 * one of these, and a view shows it as a failure with that sentence.
 */
export function isRouteNotServed(err: unknown): boolean {
  if (!(err instanceof ApiRequestError) || err.status !== 404) return false;
  return typeof err.detail !== 'string' || err.detail.trim() === '' || err.detail.trim() === ROUTE_NOT_FOUND_DETAIL;
}

/** An error body larger than this is not read: the API's own error bodies are far smaller. */
export const MAX_ERROR_BODY_BYTES = 65536;

/**
 * The error body as JSON, also when the request asked for a file. A body that is not a Blob
 * is returned as it is. A Blob that is empty, too large or not JSON gives undefined, so the
 * caller keeps the status sentence.
 */
export async function errorBodyOf(data: unknown): Promise<unknown> {
  if (typeof Blob === 'undefined' || !(data instanceof Blob)) return data;
  if (data.size === 0 || data.size > MAX_ERROR_BODY_BYTES) return undefined;
  try {
    return JSON.parse(await data.text());
  } catch {
    return undefined;
  }
}

/** Said for a request that got no answer at all: offline, a dropped connection, a blocked request. */
export const API_UNREACHABLE_MESSAGE = 'The portal API could not be reached.';

/**
 * Reads the profile again to learn the caller key. A burst of refused requests shares one
 * read. Rejects when the profile cannot be read; the key held is then left as it was.
 */
const rereadCallerKey = coalesceAsync(async (): Promise<void> => {
  await readProfile();
});

/**
 * After the gateway refused a request (403 `{"message":"Forbidden"}`): whether the request is
 * worth repeating, which is when the key held now is another one than the request carried.
 *
 * The gateway refuses a key it no longer accepts, for example one that a rotation of its
 * secret retired while the page was open. The profile is then read again, once, for the key
 * of today. When a sibling request has already done that, its result is used and nothing is
 * read. A request is repeated once (`_callerKeyRetried`), and only with another key: with the
 * same token and the same key it would be the same request, and the gateway answers that from
 * its record of the refusal.
 *
 * Never for a request that carried no key: the refusal is then not about one. That covers the
 * profile read itself, an API on another origin, and an API that hands out no key.
 */
async function hasAnotherCallerKeyFor(config: RetriableConfig): Promise<boolean> {
  if (config._callerKeyRetried || !takesCallerKey(config)) return false;
  const sent = sentCallerKey(config);
  if (sent === null) return false;
  if (callerKey === sent) {
    try {
      await rereadCallerKey();
    } catch {
      // The profile could not be read again, so there is no other key to try: the refusal stands.
      return false;
    }
  }
  return callerKey !== sent;
}

client.interceptors.response.use(
  (response) => {
    // Not once a 401 has been decided in this page load: a reload is then on its way, or the
    // failure is on the page, and the page load that follows must find the count.
    const { headers, method, url } = response.config;
    if (latched401 === null && clearsAuth401Suspicion(headers?.Authorization, isProfileRequest(method, url))) {
      endAuth401Incident();
    }
    return response;
  },
  async (error: AxiosError<ApiError>) => {
    const config = error.config as RetriableConfig | undefined;
    if (error.response?.status === 401) {
      // One retry with a force-refreshed token, capped by a flag on the request. The request
      // interceptor leaves that token in place and sets the caller key held now.
      if (config && !config._forceRefreshRetried) {
        const refreshed = await currentBearerToken({ forceRefresh: true });
        if (refreshed) {
          config._forceRefreshRetried = true;
          config.headers.Authorization = `Bearer ${refreshed}`;
          return client(config);
        }
      }
      if (latched401 === null) {
        // What this page load found when it began, not what is stored now.
        const attempts = attemptsBeforeThisLoad();
        latched401 = decide401(attempts);
        // Written before the navigation, which discards everything else on the page. When
        // the page stays, the count is written back as it was found (`countAfter401`).
        safeStorage.write(AUTH_401_COUNT_KEY, String(countAfter401(latched401, attempts)));
        if (latched401 === 'reload' && typeof window !== 'undefined') window.location.reload();
      }
      const message = latched401 === 'halt' ? AUTH_401_HALT_MESSAGE : AUTH_401_RELOAD_MESSAGE;
      return Promise.reject(new ApiRequestError(message, 401));
    }
    // A request that asked for a file (`responseType: 'blob'`) gets its error body as a Blob.
    const body = (await errorBodyOf(error.response?.data)) as ApiError | undefined;
    const status = error.response?.status;
    // The gateway refused the request before any function ran, so repeating it repeats nothing
    // that was done, a write included. One repeat, with the caller key read again.
    if (config && isGatewayForbidden(status, body) && (await hasAnotherCallerKeyFor(config))) {
      config._callerKeyRetried = true;
      return client(config);
    }
    // A refusal from the gateway or the firewall carries no `detail`; say what it was. A
    // request that got no answer has only the transport's own words ("Network Error").
    const fallback = error.response ? error.message : API_UNREACHABLE_MESSAGE;
    const message = formatApiErrorDetail(body?.detail, gatewayErrorMessage(status, body) ?? fallback);
    return Promise.reject(new ApiRequestError(message, status, body?.detail, body));
  },
);

export default client;

// --- Current user ----------------------------------------------------------

/** A Workstream tenant the caller belongs to. The UI reads `id` and `name`. */
export interface UserTenant {
  id: string;
  name: string;
  line_of_business: string;
  stages: Record<string, unknown>;
}

/**
 * `GET /users/me`. The back end decides the role; the UI only displays it. The answer also
 * carries `caller_key`, which is not part of this type: `readProfile` keeps it and hands the
 * pages the rest.
 */
export interface CurrentUser {
  email: string;
  role: string;
  /** 0 viewer, 1 operator, 2 admin. Milestone 1 uses it only to pick the default metrics scope. */
  role_level: number;
  can_deploy: boolean;
  oid: string | null;
  name: string | null;
  /** Label to show for the caller (name, then email). Never the token subject. */
  display_name?: string | null;
  /**
   * The caller's own groups, as the API read them on the token it verified: what the role and
   * the tenants follow from. For a person who signs in through the organization's identity
   * source they are what that source sent (ids, with AWS IAM Identity Center), and never the
   * group a user pool keeps for the identity provider itself. With Microsoft Entra ID they
   * are the app roles and the groups of the token. Shown in the profile menu, for reference.
   * Absent from an API that does not send them: the menu then lists none.
   */
  groups?: string[] | null;
  /** May contain an agent. The action endpoints enforce it. */
  can_contain?: boolean;
  /** May release a contained agent, unless they are the person who contained it. */
  can_release?: boolean;
  /** May create, edit, submit and delete registrations. The action endpoints enforce it. */
  can_register?: boolean;
  /** May approve and reject registrations. The action endpoints enforce it. */
  can_approve?: boolean;
  /**
   * Is shown the billed cost of the fleet (`GET /cost/summary`): one of the caller's groups
   * gives the finops or the platform role. A read, and no authority. Absent on an API without
   * billed cost.
   */
  can_read_fleet_cost?: boolean;
  /**
   * The portal's own role word, for example `approver` or `security`. `role` above is the
   * console's three-level word. Read only to leave out a link to a proposal the role cannot
   * make or decide; the action endpoints enforce every rule.
   */
  portal_role?: string | null;
  /** May answer the production approval of a Workload pipeline. Absent on an API without release approval. */
  can_approve_release?: boolean;
  /** May propose a change (a policy mode, tool subscriptions). Absent on an API without change proposals. */
  can_propose?: boolean;
  /** May approve or reject a proposal another person made. Absent on an API without change proposals. */
  can_decide_proposals?: boolean;
  /** Tenants the caller acts for: `["*"]` for every tenant, null when not known. */
  registration_tenants?: string[] | null;
  /** For a caller whose reads are scoped, only the tenants held; otherwise every tenant of the fleet. */
  tenants: UserTenant[];
  /**
   * What the caller is shown: the fleet, or only the tenants named. Absent from an API that
   * does not scope reads; the UI then says nothing about scope.
   */
  read_scope?: ReadScope | null;
}

/** The latest execution of an agent's Workload pipeline, or why there is none to show. */
export interface MyAgentPipeline {
  /** `ok`, `no_cell`, `no_pipeline_configured`, `no_executions` or `unreadable`. Another word is shown as not known. */
  state: string;
  /** With `unreadable`: the error code only. */
  error_code?: string | null;
  pipeline_name?: string | null;
  execution_id?: string | null;
  /** The pipeline service's own status word, for example `Succeeded` or `InProgress`. */
  status?: string | null;
  evaluation_gate_status?: string | null;
  started_at?: string | null;
  source_revision?: string | null;
  source_summary?: string | null;
}

/** One row of `GET /me/agents`. */
export interface MyAgent {
  agent_id: string;
  name: string;
  tenant_id?: string | null;
  environment?: string | null;
  lifecycle_state: string;
  inventory_state?: string | null;
  risk_level?: string | null;
  contained?: boolean | null;
  golden_path?: { name: string; version: string } | null;
  golden_path_support?: string | null;
  pipeline: MyAgentPipeline;
}

/** `GET /me/agents`: the agents matched by the caller's owner groups or tenants. */
export interface MyAgents {
  matched_by: { groups: string[]; tenants: string[] };
  agents: MyAgent[];
  truncated?: boolean;
  /** What the list is and is not, in the API's words. */
  note?: string | null;
  /** What the list was matched from. Absent from an API that does not scope reads. */
  read_scope?: ReadScope | null;
}

/**
 * Reads the profile, and keeps the caller key that comes with it for the requests that follow.
 * An answer without a usable `caller_key` leaves the client without one, so no caller header
 * is sent: that is an API reached directly, or an older API. The key is taken out of what is
 * returned, so it is held by this module only.
 *
 * The profile read is the one request that carries no caller header (`setCallerHeader`), so it
 * works before a key is known and after a key has been retired.
 */
async function readProfile(): Promise<CurrentUser> {
  const { data } = await client.get<CurrentUser>(PROFILE_PATH);
  callerKey = callerKeyOf(data);
  return withoutCallerKey(data);
}

export const userApi = {
  getCurrentUser: readProfile,
  /** Answers 404 on an API that does not serve it; the page then says so. */
  myAgents: async (): Promise<MyAgents> => (await client.get<MyAgents>('/me/agents')).data,
};

// --- Agents ------------------------------------------------------------------

/** `discovered` marks a runtime found in a cell that has no registry record. */
export type LifecycleState = 'proposed' | 'pending_approval' | 'approved' | 'rejected' | 'deprecated' | 'discovered';
/** Hosting platform key. `aws_bedrock` for Workstream cells; other values render verbatim. */
export type Platform = string;
export type DataClassification = 'Public' | 'Internal' | 'Confidential' | 'Restricted';
export type Origin = 'Deployed' | 'Registered';
/** How callers are authorised at the runtime, in the console's own words. Other values are shown as recorded. */
export type AuthType = 'none' | 'aws_iam' | 'custom_jwt' | (string & {});
export type IdentityStatus = 'none' | 'pending' | 'provisioned' | 'failed';

/** How an agent is known: registered, running, or both. */
export type InventoryState = 'registered_and_detected' | 'detected_only' | 'registered_only';

/** Attention flags. `null` means the flag could not be evaluated, which is not the same as false. */
export interface AgentFlags {
  unmanaged?: boolean | null;
  ownerless?: boolean | null;
  review_overdue?: boolean | null;
  inactive?: boolean | null;
  contained?: boolean | null;
}

export type RiskLevel = 'critical' | 'high' | 'medium' | 'low';

/** One reason behind a risk level. `detail` is a plain-language sentence. */
export interface RiskReason {
  code: string;
  severity: string;
  detail: string;
}

export interface AgentRisk {
  level: RiskLevel | string;
  reasons: RiskReason[];
}

/** The parts of an agent's governance document the read screens show. */
export interface AgentGovernance {
  /** The group that owns the agent: its accountable owner. */
  owner_group?: string | null;
  /** A team mailbox or channel. */
  contact?: string | null;
  /** The accountable person (name or email). Optional. */
  sponsor?: string | null;
  /** Date (YYYY-MM-DD) by which the registration must be reviewed again. */
  review_by?: string | null;
  risk_class?: string | null;
  cost_centre?: string | null;
  /** The golden path and version the registration declares. Null or absent when it declares none. */
  golden_path?: { name?: string; version?: string } | null;
}

/** `GET /agents` (array) and `GET /agents/{id}`. */
export interface Agent {
  id: string;
  /** Display name. For a registered agent this is its agent id. */
  name: string;
  /** Name of the agent's record in the registry. Null or absent for a discovered agent. */
  record_name?: string | null;
  purpose?: string;
  sponsor_oid?: string | null;
  sponsor_email?: string | null;
  business_unit?: string | null;
  region?: string | null;
  data_classification?: DataClassification | null;
  platform?: Platform | null;
  framework?: string | null;
  /** Tool gateways the agent is subscribed to. */
  mcp_server_ids: string[];
  /** Tool gateways the agent's descriptor declares; compared with its subscriptions. */
  declared_mcp_server_ids?: string[];
  origin: Origin;
  identity_status: IdentityStatus;
  lifecycle_state: LifecycleState;
  endpoint_url?: string | null;
  auth_type: AuthType;
  /** Runtime ARN of the most recently deployed environment. */
  agent_arn?: string | null;
  /** Every runtime the agent owns, as `environment -> ARN`. */
  agent_arns?: Record<string, string> | null;
  runtime_handle?: string | null;
  runtime_kind?: string | null;
  tenant_id?: string | null;
  /** `registered` when a registry record stands behind the agent, `discovered` when none does. */
  registration?: 'registered' | 'discovered' | (string & {}) | null;
  /** Whether the agent is registered, detected running, or both. Absent on an older API. */
  inventory_state?: InventoryState | string | null;
  /** Where the agent was seen, for example the registry or a runtime. Shown as recorded. */
  detection_sources?: string[] | null;
  flags?: AgentFlags | null;
  risk?: AgentRisk | null;
  /**
   * True for a retired registration with nothing deployed: no risk rule applies, and the flags
   * `unmanaged`, `ownerless`, `review_overdue` and `inactive` are null because they do not
   * apply, not because they could not be read.
   */
  obligations_closed?: boolean | null;
  /** The governance document behind a registered agent. Null for an agent that is only detected. */
  governance?: AgentGovernance | null;
  /** The accountable person, from the registration. */
  sponsor?: string | null;
  /**
   * The effective review date (YYYY-MM-DD): the latest review attestation's, else the
   * registration's own. `governance.review_by` stays the document's date.
   */
  review_by?: string | null;
  /** When the registration was last attested as reviewed, and by whom. Null when never. */
  last_reviewed_at?: string | null;
  last_reviewed_by?: string | null;
  /** The configured alias of the agent's account. Null when none is configured. */
  account_alias?: string | null;
  /** The agent's account id. Used only to derive a masked label; never shown in full. */
  account_id?: string | null;
  /**
   * `ok`, `unreachable` (a reader is configured but could not be used) or `none` (no reader in
   * the agent's account, so its status, traces, metrics and containment state cannot be read).
   */
  reader_status?: string | null;
  /** The registry's own status of the record, for a registered agent. */
  registry_status?: string | null;
  environment?: string | null;
  /** How callers are authorised at the runtime, for example `AWS_IAM`. Null when not known. */
  inbound_authorizer?: string | null;
  /** Last day with an invocation inside the inactivity window. */
  last_invoked_on?: string | null;
  /** Link to this agent in CloudWatch Omni. Opened in a new tab, never embedded. */
  omni_url?: string | null;
  /**
   * Where the declared golden-path version stands in the catalog: `supported`, `deprecated`,
   * `unsupported`, `not_released` (the catalog announces the version for a later day),
   * `not_in_catalog` or `not_declared`. Absent on an API without the catalog.
   */
  golden_path_support?: string | null;
  /**
   * The state of each security service the risk level could draw on for this agent, as
   * `source -> state` (see `PostureSource`). A source that is not `enabled` contributed nothing
   * to the level. Null when there is nothing to read; absent on an API without the posture reads.
   */
  posture_sources?: Record<string, string> | null;
  created_at: string;
  updated_at: string;
  created_by?: string | null;
}

/** Server-side filter. Search and the other filters are applied in the browser. */
export interface AgentListFilters {
  lifecycle_state?: LifecycleState;
}

export type ExportFormat = 'csv' | 'json';

export interface ExportedFile {
  blob: Blob;
  /** The `Content-Disposition` header as sent, or null when the browser may not read it. */
  contentDisposition: string | null;
  /** The `X-Portal-Read-Scope` header as sent (`fleet` or `tenants`), or null when absent or not readable. */
  readScope: string | null;
}

/** The two headers of a download the UI reads. Each is null when the browser may not read it. */
function downloadHeaders(headers: unknown): Pick<ExportedFile, 'contentDisposition' | 'readScope'> {
  const of = (name: string): string | null => {
    const value = (headers as Record<string, unknown> | null | undefined)?.[name];
    return typeof value === 'string' ? value : null;
  };
  return { contentDisposition: of('content-disposition'), readScope: of('x-portal-read-scope') };
}

export const agentsApi = {
  list: async (filters?: AgentListFilters): Promise<Agent[]> =>
    (await client.get<Agent[]>('/agents', { params: filters })).data,
  /**
   * The inventory as a file. Fetched with the bearer token like every other request, because
   * a token cannot be put in a link; the caller turns the result into a download.
   */
  exportInventory: async (format: ExportFormat): Promise<ExportedFile> => {
    const response = await client.get<Blob>('/agents/export', { params: { format }, responseType: 'blob' });
    return { blob: response.data, ...downloadHeaders(response.headers) };
  },
  get: async (id: string): Promise<Agent> =>
    (await client.get<Agent>(`/agents/${encodeURIComponent(id)}`)).data,
  /**
   * One JSON document about one agent, for an auditor. A download like the inventory export:
   * fetched with the bearer token, then saved under the name the server gave.
   */
  evidence: async (id: string): Promise<ExportedFile> => {
    const response = await client.get<Blob>(`/agents/${encodeURIComponent(id)}/evidence`, { responseType: 'blob' });
    return { blob: response.data, ...downloadHeaders(response.headers) };
  },
  /**
   * Answers 404 on an API that does not serve it (`isRouteNotServed`), and, with a sentence of
   * the API's own, for an agent the caller is not shown. The two are told apart.
   */
  toolAccess: async (id: string): Promise<AgentToolAccess> =>
    (await client.get<AgentToolAccess>(`/agents/${encodeURIComponent(id)}/tool-access`)).data,
  /** Answers 404 as `toolAccess` does. */
  posture: async (id: string): Promise<AgentPosture> =>
    (await client.get<AgentPosture>(`/agents/${encodeURIComponent(id)}/posture`)).data,
  /** Answers 404 as `toolAccess` does. */
  dataAccess: async (id: string): Promise<AgentDataAccess> =>
    (await client.get<AgentDataAccess>(`/agents/${encodeURIComponent(id)}/data-access`)).data,
};

// --- Security posture (what the account's security services hold about one agent) ---

/**
 * One finding a posture source holds about this agent. Sent only to a role that is shown detail.
 * For AWS Config an item is the result of one rule, and a compliant one is listed too.
 */
export interface PostureItem {
  /** The source's own id. Shown as it is, with only the account id of an ARN masked: it is what finds the finding in its service. */
  id?: string | null;
  /** The source's own type of the finding: a GuardDuty finding type, a control id, `ExternalAccess`, `AWS Config rule`. */
  type?: string | null;
  /** Null where the source has none (IAM Access Analyzer). */
  title?: string | null;
  /** `critical`, `high`, `medium`, `low` or `informational`. Another word is shown as recorded; none reads "Not rated". */
  severity?: string | null;
  /** The source's own status word where it has one, for example `FAILED`, `ACTIVE`, `COMPLIANT` or `NON_COMPLIANT`. Shown as recorded. */
  status?: string | null;
  updated_at?: string | null;
  /** What ties the finding to this agent: `execution_role`, `runtime` or `container_image`. */
  matched_on?: string | null;
}

/** One security service of the agent's account, and what it holds about this agent. */
export interface PostureSource {
  /** `guardduty`, `security_hub`, `inspector`, `access_analyzer` or `config`. Another word is shown as recorded. */
  source: string;
  /** `enabled`, `not_enabled`, `not_granted`, `not_readable` or `not_applicable`. Another word is shown as not known. */
  state: string;
  /**
   * A sentence to show. With `not_readable` it can be an error code alone. With `enabled` it
   * says what the read covers: for GuardDuty that one Region's detector was read, for IAM
   * Access Analyzer which zone of trust the analyzer has.
   */
  detail?: string | null;
  /** Features of the source and their state, for example `{ ai_protection: 'not_enabled' }` for GuardDuty. */
  features?: Record<string, string> | null;
  /**
   * What the source holds about this agent, counted. Per severity (`critical`, `high`, `medium`,
   * `low`; Inspector `critical` and `high`) for GuardDuty, Security Hub CSPM and Inspector;
   * `external_access` for IAM Access Analyzer; `non_compliant` for AWS Config. Null when nothing
   * was counted.
   */
  counts?: Record<string, number> | null;
  /**
   * True when more exists for this agent than was read, or may exist. It does not say that what
   * was read is the most severe part.
   */
  truncated?: boolean;
  /**
   * Security Hub CSPM: how many controls hold a finding on this Runtime. AWS Config: how many
   * rules evaluated it. Null for the other sources. Zero: nothing is known from it.
   */
  evaluated?: number | null;
  /**
   * GuardDuty: the other unarchived findings of the account and Region, which do not name this
   * agent's role. A finding about the role of an agent the caller is not shown is left out, so
   * for a caller who reads by tenant it is not the account's total.
   */
  account_findings_not_attributed?: number | null;
  /** Empty for a role that is not shown detail. */
  items?: PostureItem[];
}

/** What the posture read knows of the agent's Runtime itself. */
export interface PostureRuntime {
  /** The role the Runtime runs as. Null for a role that is not shown detail. */
  role_arn?: string | null;
  /**
   * How many other Runtimes, among the agents the caller is shown, run as the same role. A
   * finding about a shared role names the role, not one Runtime.
   */
  role_shared_with?: number | null;
  /** `code` or `container`. */
  artifact?: string | null;
  /** The container image. Null for a code artifact, and for a role that is not shown detail. */
  container_image?: string | null;
  /** `PUBLIC` or `VPC`. */
  network_mode?: string | null;
  /**
   * True when a statement of the Runtime's resource policy allows every principal without a
   * condition. Null when not read. What `true` means depends on `inbound_authorizer`.
   */
  resource_policy_public?: boolean | null;
  /**
   * `AWS_IAM` or `CUSTOM_JWT`: who authorizes a caller of the Runtime. Null when not read, absent
   * on an API that does not send it. Only with `AWS_IAM` is a statement for every principal a
   * risk: with `CUSTOM_JWT` the service requires that principal and checks the caller's token
   * before it evaluates the policy.
   */
  inbound_authorizer?: string | null;
}

/** `GET /agents/{id}/posture`. */
export interface AgentPosture {
  agent_id: string;
  /** When the sources were read. A finding cleared since then can still be listed. */
  assessed_at?: string | null;
  /** False when nothing could be read for this agent; `detail` says why. */
  readable: boolean;
  detail?: string | null;
  /** True when the caller's role is sent the findings, the role and the image. */
  details_shown?: boolean;
  runtime?: PostureRuntime | null;
  sources?: PostureSource[];
}

// --- Data access (declared by the registration, beside what the Runtime's role can reach) ---

/** A data store the identity policies of the Runtime's role name. */
export interface DataStore {
  /** `s3_bucket`, `knowledge_base`, `memory`, `dynamodb_table` or `secret`. Another word is shown as recorded. */
  kind: string;
  /** The store's ARN. Null for a role that is not shown detail. */
  resource?: string | null;
  /** `read`, `write` or `read_write`. */
  access?: string | null;
  /** True when the statement that grants it carries a condition, which is not evaluated. */
  conditional?: boolean;
  /** `code_artifact` for the bucket that holds the Runtime's own code. It takes part in no finding. */
  label?: string | null;
  /** The value of the store's classification tag. Null when it carries none, or the tag could not be read. */
  classification?: string | null;
  /** Whether the registration names the store. Null where a registration cannot name one. */
  declared?: boolean | null;
}

/** What was read of one AgentCore Memory: settings only, never an event. */
export interface ObservedMemory {
  memory_id?: string | null;
  /** The Memory's ARN. Null for a role that is not shown detail. */
  resource?: string | null;
  /** The registration names it. */
  declared?: boolean | null;
  /** The role's policies grant it. Null when not every policy of the role was read, so that it is not known. */
  granted?: boolean | null;
  /** Encrypted with a customer managed key. Null when the Memory could not be read. */
  customer_managed_key?: boolean | null;
  event_expiry_days?: number | null;
  strategies?: number | null;
  classification?: string | null;
}

/** The guardrails the role's policies name, and whether they hold a sensitive-information policy. */
export interface ObservedGuardrail {
  /**
   * `named`: the policies name one or more guardrails. `none`: they name none. Another word
   * (`inference_gateway`, `not_attributable`, `not_readable`) is explained by `detail`.
   */
  state: string;
  count?: number | null;
  detail?: string | null;
  /** Null when the named guardrails hold no sensitive-information policy. */
  sensitive_information?: {
    pii_entity_types?: number | null;
    blocked?: number | null;
    anonymized?: number | null;
    regexes?: number | null;
  } | null;
}

/** A difference between what is declared and what is observed. `detail` is a sentence to show. */
export interface DataFinding {
  code: string;
  severity: string;
  detail?: string | null;
}

/**
 * What an empty list of findings means (`AgentDataAccess.comparison`). `complete`: every
 * comparison was made and nothing but the standing limits applies. `partial`: something was not
 * read or not compared, and `limits` says what. `not_registered`: the agent has no registration,
 * so nothing was compared with one.
 */
export type DataComparison = 'complete' | 'partial' | 'not_registered';

/** `GET /agents/{id}/data-access`. */
export interface AgentDataAccess {
  agent_id: string;
  /**
   * When the role's policies, and the tags and settings of what they name, were read. That read
   * is kept for up to 15 minutes, so it is not the time of the request.
   */
  assessed_at?: string | null;
  /** False when the role's policies could not be read for this agent; `detail` says why. */
  readable: boolean;
  detail?: string | null;
  /** True when the caller's role is sent the names of the role and of the stores. */
  details_shown?: boolean;
  declared?: {
    /** `public`, `internal`, `confidential` or `restricted`. */
    data_classification?: string | null;
    memory_id?: string | null;
    /** False for an agent with no registration: nothing is declared then. */
    registered?: boolean | null;
  } | null;
  observed?: {
    /** What "observed" rests on, as words to show. */
    basis?: string | null;
    role_arn?: string | null;
    policies_read?: number | null;
    /** True when the role carries more policies than were read. */
    policies_truncated?: boolean;
    /**
     * The kinds of which the policies allow every store: `s3_bucket`, `knowledge_base`, `memory`,
     * `dynamodb_table`, `secret`. An entry in another form (an object that names a kind) is read too.
     */
    unbounded?: unknown[];
    stores?: DataStore[];
    /** Stores per kind. Sent to every role; a role that is not shown detail gets no `stores`. */
    counts?: Record<string, number> | null;
    memory?: ObservedMemory[];
    guardrail?: ObservedGuardrail | null;
  } | null;
  findings?: DataFinding[];
  /**
   * What an empty `findings` means: see `DataComparison`. Null when nothing was read; absent on
   * an API that does not send it. Only `complete` is worded as "no difference was found".
   */
  comparison?: string | null;
  /**
   * What the comparison does not cover, as sentences. Always shown. Whether the comparison is
   * complete is read from `comparison`, never from how many entries this holds.
   */
  limits?: string[];
}

// --- Tool-level effective access (policy-engine layer only) --------------------

/** A reason behind a verdict. `text` is a sentence to show; `code` is for tests and support. */
export interface ToolAccessReason {
  code: string;
  text: string;
}

/** One tool of one gateway, as the policy engine would decide a call from this agent. */
export interface ToolAccess {
  tool_name: string;
  /** The action name a policy uses: `<target>___<tool>`. */
  qualified_name?: string | null;
  tool_id?: string | null;
  target_name?: string | null;
  target_status?: string | null;
  /** `approved`, `deprecated`, `not_registered`, or the record's own status. */
  catalogue?: string | null;
  /** In the registration's subscribed tools. Null when there is no registration. */
  declared?: boolean | null;
  /** `permit`, `no_permit`, `conditional`, `not_analysed` or `not_evaluated`. */
  policy: string;
  policy_ids?: string[];
  /** `runtime_role`, `any_oauth_user`, `oauth_groups`, `none` or `unknown`. */
  principal_match?: string | null;
  groups?: string[];
  /** `allowed`, `conditional`, `allowed_unenforced`, `denied` or `unknown`. */
  effective: string;
  /** What enforcing would decide. Set only while the engine logs without enforcing. */
  would_be?: string | null;
  reasons?: ToolAccessReason[];
}

export interface GatewayToolAccess {
  mcp_id: string;
  mcp_name: string;
  /** How the agent is linked to the gateway: `registry`, `runtime_env` or `tags`. */
  link_source?: string | null;
  /** `none`, `log_only`, `enforce` or `unknown`. */
  enforcement_mode: string;
  engine_id?: string | null;
  tools: ToolAccess[];
  /** Tool ids the registration declares that the gateway does not serve. */
  declared_not_deployed?: string[];
  warnings?: string[];
}

/** `GET /agents/{id}/tool-access`. */
export interface AgentToolAccess {
  agent_id: string;
  evaluated_at?: string | null;
  /** False when the role the agent runs as could not be read; no permit can then be matched. */
  runtime_role_known: boolean;
  gateways: GatewayToolAccess[];
  /** The layers this analysis does not cover, as sentences. Always shown. */
  not_evaluated?: string[];
}

// --- Runtime status, deployment history, release evidence --------------------

/** `GET /agents/{id}/runtime`. */
export interface RuntimeStatus {
  agent_id: string;
  /** The environment this reading describes. */
  stage: string;
  /** Free-form status word; narrow it with `runtimeStatusBadge` before display. */
  status: string;
  runtime_arn?: string | null;
  image_tag?: string | null;
  checked_at: string;
  /** A short, safe hint. Never an ARN, a token or a response body. */
  detail?: string | null;
}

export type DeploymentOutcome = 'started' | 'succeeded' | 'failed';

/** One row of `GET /agents/{id}/deployments`: one attempt to put one image on one environment. */
export interface Deployment {
  id: string;
  repo_id: string;
  agent_id?: string | null;
  mcp_server_id?: string | null;
  stage: string;
  seq_key: string;
  image_tag: string;
  source_sha?: string | null;
  build_id?: string | null;
  outcome: DeploymentOutcome;
  actor?: string | null;
  actor_kind?: string | null;
  started_at: string;
  completed_at?: string | null;
  error?: string | null;
}

export type ToolMatch = 'exact' | 'in_order' | 'any_order' | 'off';
export type ArgsMatch = 'exact' | 'subset' | 'off';

export interface EvalConfig {
  version: 1;
  dataset: string;
  checks: { tools: ToolMatch; args: ArgsMatch; no_error: boolean };
  judges: string[];
  gate: { checks: 'all_pass'; judge_min_mean: number };
}

export type EvalRunStatus = 'running' | 'passed' | 'failed' | 'error' | 'not_observed' | 'unknown';

export interface EvalRunSummary {
  items: number;
  checks_passed: number;
  checks_failed: number;
  judge_means: Record<string, number | null>;
}

export interface EvalRun {
  run_id: string;
  repo_id: string;
  agent_id: string;
  project_id: string;
  stage: string;
  git_sha?: string | null;
  item_count?: number | null;
  digest?: string | null;
  build_tag?: string | null;
  trigger: 'manual' | 'auto';
  started_by: string;
  started_at: string;
  finished_at?: string | null;
  status: EvalRunStatus;
  /** Present for a CodePipeline execution. Its overall status is separate from the evaluation action. */
  pipeline?: {
    execution_id: string;
    pipeline_name?: string | null;
    pipeline_region?: string | null;
    trigger_type?: string | null;
    status: string;
    evaluation_gate_status?: string | null;
  } | null;
  config: EvalConfig;
  summary?: EvalRunSummary | null;
  gate?: { passed: boolean; reasons: string[] } | null;
  baseline?: { run_id: string; build: string; checks_passed: number; checks_total: number; judge_mean: number | null } | null;
  regressions?: string[];
}

/** The Workstream cell whose pipeline holds an approval: what a decision names. */
export interface ReleaseCell {
  tenant_id: string;
  /** The Workstream's agent id as the cell's configuration has it. Not an `Agent.id`. */
  agent_id: string;
  environment: string;
}

/**
 * A production approval of the agent's Workload pipeline that waits for an answer. The token
 * the pipeline service issues for it is never sent to the browser.
 */
export interface PendingApproval {
  /** The execution that waits. Sent back with a decision, so that a decision is about what was shown. */
  execution_id: string;
  /** The stage and the manual approval action of the pipeline, for example `Prod` and `ProdApproval`. */
  stage?: string | null;
  action?: string | null;
  waiting_since?: string | null;
  pipeline_name?: string | null;
  /** What a decision is addressed to: its agent id goes in the path, its tenant and environment in the body. */
  cell?: ReleaseCell | null;
  /**
   * What the execution that waits deployed before this approval, which a rejection does not
   * take back: one sentence of the API for each deployment action that succeeded in the
   * account of the Workstream's production cell, shown as sent. Empty when no deployment
   * action of the execution succeeded there before the approval. Null, or absent from an API
   * that does not send it: it cannot be told, and the page then claims nothing about it.
   */
  deployed_before?: string[] | null;
}

/** The `EvaluationGate` action of the execution that waits. */
export interface ReleaseGate {
  /** False: the pipeline has no action of that name, and an approval needs the evidence attested. */
  in_pipeline?: boolean | null;
  /** False when the pipeline has one and its runs in this execution could not be read to their end. */
  read?: boolean | null;
  /** The pipeline service's word for its newest run: `Succeeded`, `Failed`, `InProgress` or `Abandoned`. Null when it did not run, or was not read. */
  status?: string | null;
  summary?: string | null;
  started_at?: string | null;
  finished_at?: string | null;
}

/** What the agent's registration says, as the inventory holds it. */
export interface ReleaseRegistration {
  registered?: boolean | null;
  /** The registry's own status. Null without a registration. */
  status?: string | null;
  lifecycle_state?: string | null;
  /** The effective review date, YYYY-MM-DD. */
  review_by?: string | null;
  last_reviewed_at?: string | null;
}

/**
 * What stands beside a release decision: the same document for every person who reads the
 * agent. The front end words the facts below, shows any other fact the API sends under its
 * own name, and sends `evidence_sha256` back with the decision.
 */
export interface ReleaseEvidence {
  agent_id?: string | null;
  agent_name?: string | null;
  cell?: ReleaseCell | null;
  pipeline_name?: string | null;
  execution_id?: string | null;
  stage?: string | null;
  action?: string | null;
  waiting_since?: string | null;
  /** The revision the execution releases. Null when the execution is not among the newest the portal lists. */
  source_revision?: string | null;
  source_summary?: string | null;
  evaluation_gate?: ReleaseGate | null;
  registration?: ReleaseRegistration | null;
  risk_level?: string | null;
  /** The codes of the risk reasons. */
  risk_reasons?: string[] | null;
  /** Null: not known. */
  contained?: boolean | null;
  /** The proposals of the Workstream that were approved in the last `proposals_window_days` days, newest first. */
  approved_proposals?: { proposal_id?: string | null; approved_at?: string | null }[] | null;
  /** False when that could not be read: an empty list then does not mean "none". */
  proposals_read?: boolean | null;
  proposals_window_days?: number | null;
  /** What a person may want to look at as well and this document does not hold, as sentences. */
  not_included?: string[] | null;
  /** SHA-256 of this document. Identifies exactly this evidence. */
  evidence_sha256?: string | null;
  [fact: string]: unknown;
}

/**
 * A manual approval the agent's pipeline is paused at and the portal does not decide: a
 * hand-off before a stage, or the review of a change set. It is shown, and nothing of it is
 * ever sent back: the step is answered in the pipeline. The token the pipeline service issues
 * for it is never sent to the browser.
 */
export interface ReleasePause {
  /** The stage and the action as the pipeline names them, for example `RegistryRoles` and `GatewayPermissionReady`. */
  stage?: string | null;
  action?: string | null;
  /** The execution the stage holds. Null where the pipeline's state names none. */
  execution_id?: string | null;
  /** Since when the step waits, where the pipeline's state says a time. It usually says none: null. */
  since?: string | null;
}

/**
 * Whether a production approval of the agent's pipeline waits, and what the caller may do
 * about it. The two booleans are the API's aid for the page: the release approval function
 * reads the pipeline again and decides itself.
 */
export interface ReleaseApproval {
  /**
   * `not_active` (release approval is not switched on), `no_pipeline`, `not_readable`, `none`
   * (nothing waits), `not_decidable` (one is in progress and cannot be decided through the
   * portal), `paused_elsewhere` (no production approval waits, and the pipeline is paused at a
   * manual approval the portal does not decide) or `waiting`. Another word is shown as not
   * known, and nothing is offered.
   */
  state: string;
  /** A sentence for every state but `none` and `waiting`. */
  detail?: string | null;
  /** With `not_readable`: the error code. */
  error_code?: string | null;
  can_approve?: boolean;
  can_reject?: boolean;
  /** Why not, as the function would say it, with the rule's id. Null when the decision is open to the caller. */
  approve_refusal?: string | null;
  reject_refusal?: string | null;
  /** True when an approval needs `evidence_attested`: the pipeline has no evaluation gate. */
  attestation_required?: boolean;
  /**
   * With `paused_elsewhere`: the manual approvals the pipeline is paused at, in the pipeline's
   * own order, at most 20. Empty in every other state, and absent from an API without the field.
   */
  paused_at?: ReleasePause[] | null;
  /** How many more such steps wait than `paused_at` lists. */
  paused_more?: number | null;
}

/** One event of the release decisions taken through the portal for the agent's Workstream. */
export interface ReleaseDecisionEvent {
  event_id: string;
  request_id: string;
  at: string;
  /** `intent` or `result`. */
  phase: string;
  /** `release_approve` or `release_reject`. */
  action: string;
  /** `allowed`, `denied` or `failed`. */
  outcome: string;
  reason?: string | null;
  actor_label?: string | null;
  actor_role?: string | null;
  /** What the pipeline was told (`Approved` or `Rejected`), or `unknown` when it is not known whether it received the decision. */
  status_after?: string | null;
  /** The pipeline execution whose approval waited. */
  execution_id?: string | null;
  /** True when the person stated that the evidence was reviewed. */
  evidence_attested?: boolean | null;
}

/** A promotion made without a passing evaluation, with the reason recorded. */
export interface PromoteOverride {
  repo_id: string;
  digest: string | null;
  build_tag?: string | null;
  by: string;
  by_name?: string | null;
  reason: string;
  at: string;
}

/** `GET /agents/{id}/evals/runs`. */
export interface EvalRuns {
  runs: EvalRun[];
  overrides: PromoteOverride[];
  current_digest: string | null;
  current_build_tag?: string | null;
  current_run: EvalRun | null;
  /** Short, safe notes about gaps in the evidence. */
  warnings?: string[];
  /**
   * The production approval that waits, and the evidence beside it. Both are null unless
   * `release_approval.state` is `waiting`; all four fields below are absent on an API without
   * release approval.
   */
  pending_approval?: PendingApproval | null;
  release_evidence?: ReleaseEvidence | null;
  /** Whether an approval waits at all, and what the caller may do about it. */
  release_approval?: ReleaseApproval | null;
  /** The newest release decisions of the agent's Workstream taken through the portal, newest first, refusals included. */
  release_decisions?: ReleaseDecisionEvent[] | null;
  /** True when the history holds older events than the ones listed. */
  release_decisions_truncated?: boolean;
}

export const agentOpsApi = {
  runtime: async (agentId: string, params?: { stage?: string }): Promise<RuntimeStatus> =>
    (await client.get<RuntimeStatus>(`/agents/${encodeURIComponent(agentId)}/runtime`, {
      params: { stage: params?.stage },
    })).data,
  /** Newest first. `stage` omitted means every environment. */
  deployments: async (
    agentId: string,
    params?: { stage?: string; limit?: number },
  ): Promise<Deployment[]> =>
    (await client.get<Deployment[]>(`/agents/${encodeURIComponent(agentId)}/deployments`, {
      params: { stage: params?.stage, limit: params?.limit },
    })).data,
  evalRuns: async (agentId: string): Promise<EvalRuns> =>
    (await client.get<EvalRuns>(`/agents/${encodeURIComponent(agentId)}/evals/runs`)).data,
};

// --- Tool gateways (wire name: MCP servers) -----------------------------------

export type McpServerKind = 'gateway' | 'standard' | 'runtime';

export interface McpTool {
  name: string;
  description?: string;
  input_schema: Record<string, unknown>;
  /** The id of the tool's record in the tools catalog. Null or absent for a tool that has none. */
  tool_id?: string | null;
}

/**
 * The modes this build words. The API also sends `unknown` for a gateway no reader read; that
 * and any other value are shown as unknown, never as `none`.
 */
export type CedarEnforcementMode = 'none' | 'log_only' | 'enforce';

export interface CedarCondition {
  param: string;
  op: string;
  value: string;
  type: string;
}

export interface CedarPolicyRow {
  policy_id: string;
  /** Principal the policy names. Empty in the default profile, where callers are IAM roles. */
  user_oid?: string | null;
  user_label?: string | null;
  /** Tool the policy covers; null or absent means every tool. */
  tool?: string | null;
  /**
   * `allow` or `deny`, or `unknown` for a policy whose statement the API could not read.
   * Anything that is not one of the first two is shown as not known, never as a permit.
   */
  effect: string;
  conditions?: CedarCondition[];
  /** True when the row was generated by tooling rather than authored as Cedar text. */
  managed?: boolean;
  /** The policy's statement as stored. Empty when the API did not find it: the effect is then not known. */
  cedar_text: string;
  kind?: 'contain' | null;
  agent_app_id?: string | null;
  /**
   * The policy's own enforcement mode: `ACTIVE`, or `LOG_ONLY` for a policy whose decision is
   * logged and not enforced whatever the gateway's mode. Absent from an API that does not send it.
   */
  policy_mode?: string | null;
}

/** `GET /mcp-servers/{id}/policies`. */
export interface CedarPolicySet {
  /** `none`, `log_only`, `enforce`, or `unknown` for a gateway no reader read. */
  enforcement_mode: string;
  engine_id?: string | null;
  policies: CedarPolicyRow[];
  /** Short, safe notes about gaps in the policy read. */
  warnings?: string[];
}

/** `GET /mcp-servers/{id}/policy-enforcement`. */
export interface CedarEnforcement {
  /** `none`, `log_only`, `enforce`, or `unknown` for a gateway no reader read. */
  enforcement_mode: string;
  /** Why the mode is unknown, as a sentence to show. */
  detail?: string | null;
}

/** `GET /mcp-servers` (array) and `GET /mcp-servers/{id}`. */
export interface McpServer {
  id: string;
  name: string;
  description?: string;
  kind: McpServerKind;
  owner_oid?: string | null;
  owner_email?: string | null;
  business_unit?: string | null;
  region?: string | null;
  data_classification?: DataClassification | null;
  endpoint_url?: string | null;
  version: string;
  available_tools: McpTool[];
  gateway_arn?: string | null;
  project_id?: string | null;
  repo_id?: string | null;
  cedar_policy_engine_id?: string | null;
  cedar_policy_engine_arn?: string | null;
  /** `none`, `log_only`, `enforce`, or `unknown` for a gateway no reader read. */
  cedar_enforcement_mode?: string;
  gateway_id?: string | null;
  gateway_url?: string | null;
  runtime_arn?: string | null;
  identity_status: IdentityStatus;
  lifecycle_state: LifecycleState;
  tenant_id?: string | null;
  /**
   * With `tenant_id`, the Workstream the gateway's own tags name: its agent id in the cell
   * configuration, not an `Agent.id`. Null for a gateway whose tags name none, and for a
   * reference. Absent from an API that does not send it.
   */
  agent_id?: string | null;
  /** True when every tenant may subscribe to this gateway. */
  shared?: boolean;
  /** The epoch when the API could not know the time. */
  created_at: string;
  updated_at: string;
  created_by?: string | null;
  /** The gateway's account, and its configured alias when there is one. */
  account_id?: string | null;
  account_alias?: string | null;
  environment?: string | null;
  /** `AWS_IAM`, `CUSTOM_JWT` or `NONE`; null when the detection does not carry it. */
  authorizer_type?: string | null;
  /** For example `MCP`. */
  protocol?: string | null;
  /** `cell_reader`, `organization_registry`, or both. */
  detection_sources?: string[] | null;
  /**
   * `ok` when a cell reader read the gateway. Otherwise it is known from the organization
   * registry only, and nothing of its tools, tenant, policy engine or policies is known:
   * `none` (no reader role in its account), `unreachable` (the reader role could not be used)
   * or `not_listed` (the reader works but did not list it).
   */
  reader_status?: string | null;
  /**
   * Why something of the gateway is not shown, as a sentence: for a gateway no reader read, why
   * its tools and policy are missing; for a reference, what is and is not shown of it.
   */
  detail?: string | null;
  /**
   * True for a gateway of a tenant the caller does not hold, listed because an agent the caller
   * is shown subscribes to it. Only its name, Region, ARN, policy mode, state, authorizer and
   * protocol are sent, and `available_tools` holds only the tools those agents subscribe to.
   * Its description, endpoint, tenant, account and policy engine are not sent.
   */
  reference?: boolean;
}

/** One row of `GET /mcp-servers/{id}/grants`: an agent connected to the gateway. */
export interface Grant {
  assignment_id: string;
  principal_id: string;
  principal_display: string;
  principal_type: 'User' | 'Group' | 'ServicePrincipal';
  role: 'Invoker' | 'Admin';
}

export const mcpServersApi = {
  list: async (): Promise<McpServer[]> => (await client.get<McpServer[]>('/mcp-servers')).data,
  get: async (id: string): Promise<McpServer> =>
    (await client.get<McpServer>(`/mcp-servers/${encodeURIComponent(id)}`)).data,
  policies: async (id: string): Promise<CedarPolicySet> =>
    (await client.get<CedarPolicySet>(`/mcp-servers/${encodeURIComponent(id)}/policies`)).data,
  policyEnforcement: async (id: string): Promise<CedarEnforcement> =>
    (await client.get<CedarEnforcement>(`/mcp-servers/${encodeURIComponent(id)}/policy-enforcement`)).data,
  connectedAgents: async (id: string): Promise<Grant[]> =>
    (await client.get<Grant[]>(`/mcp-servers/${encodeURIComponent(id)}/grants`)).data,
  /**
   * `days` is 1 to 14. Answers 404 on an API that does not serve it (`isRouteNotServed`), and,
   * with a sentence of the API's own, for a gateway the caller is not shown. The two are told apart.
   */
  promotionCheck: async (id: string, days: number): Promise<PromotionCheck> =>
    (await client.get<PromotionCheck>(`/mcp-servers/${encodeURIComponent(id)}/promotion-check`, { params: { days } })).data,
};

/** Decision counts of one tool, for one operation, in the window of a promotion check. */
export interface PromotionToolRow {
  /** The tool as the decision metrics name it: `<target>___<tool>`. */
  tool_name: string;
  /** The policy engine's operation name: `AuthorizeAction` or `PartiallyAuthorizeActions`. */
  operation?: string | null;
  allow?: number | null;
  deny?: number | null;
  /**
   * Requests on this tool that were denied because no policy applied to them: the default
   * denial of an engine that holds permits only. Absent from an API that does not count them
   * per tool; the table then has no such column.
   */
  no_determining_policy?: number | null;
  /** False for a tool name seen in the decisions that the gateway does not list. */
  listed?: boolean | null;
}

/**
 * `GET /mcp-servers/{id}/promotion-check`: what the policy engine decided while it only logged,
 * read from its decision metrics. The metrics name no caller.
 */
export interface PromotionCheck {
  gateway_id?: string | null;
  engine_id?: string | null;
  /** The gateway's policy mode when the check ran: `none`, `log_only`, `enforce` or `unknown`. */
  mode: string;
  window?: { from?: string | null; to?: string | null; days?: number | null } | null;
  /** `clean`, `would_deny`, `no_traffic`, `not_applicable` or `not_readable`. Another word is shown as not known. */
  verdict: string;
  totals?: {
    allow?: number | null;
    deny?: number | null;
    no_determining_policy?: number | null;
    mismatch_errors?: number | null;
  } | null;
  tools?: PromotionToolRow[];
  /** Tools the gateway lists for which no decision was logged in the window. */
  tools_not_exercised?: string[];
  /** `metrics`: `ok` or `not_readable`. `spans`: `ok`, `none` or `not_readable`. */
  sources?: { metrics?: string | null; spans?: string | null } | null;
  /** Hash of the check without its samples, so two people can tell they read the same one. */
  check_sha256?: string | null;
  warnings?: string[];
}

/** One row of `GET /agents/{id}/mcp-grants`: a tool gateway the agent is subscribed to. */
export interface AgentMcpGrant {
  mcp_id: string;
  mcp_name: string;
  role: string;
  assignment_id: string;
}

export const agentMcpGrantsApi = {
  list: async (agentId: string): Promise<AgentMcpGrant[]> =>
    (await client.get<AgentMcpGrant[]>(`/agents/${encodeURIComponent(agentId)}/mcp-grants`)).data,
};

// --- Access graph ---------------------------------------------------------------

export interface GraphNode {
  type: 'user' | 'group' | 'agent' | 'mcp';
  id: string;
  label: string;
  /** The record id behind the node (agent id, gateway id, or principal id). */
  ref_id: string;
  metadata: Record<string, unknown>;
}

export interface GraphEdge {
  id: string;
  source: string;
  target: string;
  type: 'access' | 'can_call';
  role: string;
  /** True when the target gateway has Cedar enforcement on. */
  has_policy?: boolean;
}

/** `GET /governance-graph`. */
export interface GovernanceGraph {
  nodes: GraphNode[];
  edges: GraphEdge[];
  /** What the graph covers. Absent from an API that does not scope reads. */
  read_scope?: ReadScope | null;
}

/** `GET /principals/{id}`. */
export interface PrincipalDetail {
  id: string;
  display_name: string;
  kind: 'user' | 'group';
  user_principal_name?: string | null;
  mail?: string | null;
  job_title?: string | null;
  group_names?: string[];
}

export const governanceGraphApi = {
  get: async (): Promise<GovernanceGraph> => (await client.get<GovernanceGraph>('/governance-graph')).data,
  principal: async (id: string, kind: 'user' | 'group'): Promise<PrincipalDetail> =>
    (await client.get<PrincipalDetail>(`/principals/${encodeURIComponent(id)}`, { params: { kind } })).data,
};

// --- Observability ----------------------------------------------------------------

export type MetricsScope = 'platform' | 'tenant';

/** `GET /agents/{id}/traces`. */
export interface TracePage {
  data: TraceRow[];
  total: number;
  warnings?: string[];
}

export const observabilityApi = {
  getSettings: async (): Promise<ObservabilitySettings> =>
    (await client.get<ObservabilitySettings>('/observability/settings')).data,
  getMetrics: async (
    scope: MetricsScope,
    params: { dateFrom: string; dateTo: string },
  ): Promise<ScopeMetrics> =>
    (await client.get<ScopeMetrics>('/observability/metrics', {
      params: { scope, date_from: params.dateFrom, date_to: params.dateTo },
    })).data,
  getAgentMetrics: async (
    agentId: string,
    params: { dateFrom: string; dateTo: string },
  ): Promise<AgentMetrics> =>
    (await client.get<AgentMetrics>(`/agents/${encodeURIComponent(agentId)}/metrics`, {
      params: { date_from: params.dateFrom, date_to: params.dateTo },
    })).data,
  getAgentTraces: async (
    agentId: string,
    params: { page: number; limit: number },
  ): Promise<TracePage> =>
    (await client.get<TracePage>(`/agents/${encodeURIComponent(agentId)}/traces`, {
      params: { page: params.page, limit: params.limit },
    })).data,
};

// --- Guardrail profiles -----------------------------------------------------------

export const guardrailsApi = {
  list: async (): Promise<GuardrailTemplate[]> => (await client.get<GuardrailTemplate[]>('/guardrails')).data,
  get: async (templateId: string): Promise<GuardrailTemplate> =>
    (await client.get<GuardrailTemplate>(`/guardrails/${encodeURIComponent(templateId)}`)).data,
};

// --- Fleet health (new in the portal) ---------------------------------------------

export type CellHealthState = 'healthy' | 'needs_attention' | 'critical' | 'no_data';

/** Health of one Workstream cell: one agent in one environment. */
export interface FleetCell {
  tenant_id: string;
  /** The agent's id in the cell configuration. A label, not necessarily a registry id. */
  agent_id: string;
  /** `Agent.id` to link to, or null when no registry agent is known for the cell. */
  agent_ref?: string | null;
  environment: string;
  /** A display alias. Never an account id. */
  account_alias: string;
  region: string;
  state: CellHealthState;
  alarms_in_alarm: number;
  /** False when the cell's telemetry could not be read; `state` is then `no_data`. */
  reachable: boolean;
  /** Optional short, safe explanation of the state. */
  detail?: string | null;
  /** Link to this cell's agent in CloudWatch Omni. */
  omni_url?: string | null;
}

/** Cell counts per state. The API may add further counters; the UI reads these four. */
export type FleetTotals = Record<CellHealthState, number>;

/** `GET /fleet/health`. */
export interface FleetHealth {
  checked_at: string;
  cells: FleetCell[];
  totals: FleetTotals;
  /** What the cells and totals cover. Absent from an API that does not scope reads. */
  read_scope?: ReadScope | null;
}

/**
 * `GET /fleet/summary`: counts across the whole inventory. For each flag, `flags` counts the
 * agents that have it set and `flags_unknown` those for which it could not be evaluated.
 */
export interface FleetSummary {
  generated_at?: string | null;
  agents_total: number;
  by_inventory_state?: Record<string, number> | null;
  by_lifecycle?: Record<string, number> | null;
  by_risk_level?: Record<string, number> | null;
  flags?: Record<string, number> | null;
  flags_unknown?: Record<string, number> | null;
  gateways_total?: number | null;
  /** Tool gateways per policy mode: `enforce`, `log_only`, `none`. */
  gateways_by_policy_mode?: Record<string, number> | null;
  /** `ok`, `disabled` when no discovery registry is configured, or an error code. */
  organization_registry?: string | null;
  /** `ok`, `disabled` when there is no audit table, or an error code: then each review date is the registration's own. */
  review_attestations?: string | null;
  /** Cells whose inventory could not be read, so the counts may be incomplete. */
  unreachable_cells?: number | null;
  /** Days without an invocation after which an agent counts as inactive. */
  inactive_days?: number | null;
  /** CloudWatch Omni domain to link out to, when the fleet has exactly one. */
  omni_url?: string | null;
  /** Every CloudWatch Omni domain of the configured cells. */
  omni_domains?: OmniDomain[] | null;
  /**
   * The agents at high or critical risk, at most 20. The fleet page does not read it: it builds
   * its own list from the inventory so that flagged agents at a lower level are listed too.
   */
  needs_attention?: unknown[] | null;
  warnings?: string[] | null;
  /** What the counts cover: the fleet, or only the caller's tenants. Absent from an API that does not scope reads. */
  read_scope?: ReadScope | null;
}

/** A CloudWatch Omni domain of a configured cell. */
export interface OmniDomain {
  account_alias: string;
  region?: string | null;
  url?: string | null;
}

/** One account and Region the portal reads, and which of its security services could be read there. */
export interface FleetPostureAccount {
  /** The configured alias of the account. */
  account_alias?: string | null;
  /** Used only to derive a masked label; never shown in full. */
  account_id?: string | null;
  region?: string | null;
  /**
   * True when the portal's configuration says that a cell of this account and Region granted the
   * posture reads, so that they were asked for. It does not say that the cell's reader holds
   * them: a cell that has not deployed the grant shows as sources that are `not_readable`.
   */
  granted?: boolean | null;
  /** The state of each source, as `source -> state` or as a list of `{ source, state }` (see `PostureSource`). */
  sources?: Record<string, string> | { source: string; state: string }[] | null;
  /**
   * `source -> why its state is what it is`, for a source that is `not_enabled` or
   * `not_readable`: a sentence, or the AWS error code alone. Null for a source in another state.
   * Absent on an API that does not send it.
   */
  source_details?: Record<string, string | null> | null;
  /** The state of the GuardDuty AI Protection feature: `enabled` or `not_enabled`. Null when GuardDuty was not read. */
  ai_protection?: string | null;
  /** Unarchived GuardDuty findings that name the role of an agent the caller is shown in this account and Region. */
  findings_attributed?: number | null;
  /**
   * Unarchived GuardDuty findings of this account and Region that name no agent's role. A finding
   * about the role of an agent the caller is not shown is in neither count.
   */
  findings_not_attributed?: number | null;
}

/** `GET /fleet/posture`. The rows are also accepted as a bare array. */
export interface FleetPosture {
  generated_at?: string | null;
  accounts: FleetPostureAccount[];
  /** What the rows cover. Absent from an API that does not scope reads. */
  read_scope?: ReadScope | null;
}

/** Whether the tenant-tag guard was found on a shared account. Reported only: it changes no authority. */
export interface TenantTagGuard {
  /** `verified`, `not_found` or `unknown`. Another word is treated as unknown, never as verified. */
  state: string;
  checked_at?: string | null;
  /** With `verified`: the service control policy that holds the guard's statements. */
  policy_name?: string | null;
  /** With `verified`: `account`, `ou` or `root`. */
  attached_to?: string | null;
  /** Why the guard was not found or could not be checked, as a sentence to show. */
  detail?: string | null;
}

/** One row of `GET /fleet/shared-accounts`: an account and Region that several tenants share. */
export interface SharedAccount {
  /** Used only to derive a masked label; never shown in full. */
  account_id?: string | null;
  account_alias?: string | null;
  region?: string | null;
  tenants: string[];
  tenant_tag_guard?: TenantTagGuard | null;
}

export interface FleetDashboardSections {
  summary: FleetSummary;
  agents: Agent[];
  health: FleetHealth;
  posture: FleetPosture | FleetPostureAccount[];
  observed: ObservedServices;
}

/** Each section is read for the same caller. An unavailable section carries an error and null data. */
export type FleetDashboard = {
  [Section in keyof FleetDashboardSections]: FleetDashboardSections[Section] | null;
} & {
  errors: Partial<Record<keyof FleetDashboardSections, string>>;
  oversized_sections?: (keyof FleetDashboardSections)[];
};

export interface FleetAgentsPage {
  items: { id: string; name: string }[];
  next_after: string | null;
  read_scope: ReadScope;
}

export const fleetApi = {
  dashboard: async (): Promise<FleetDashboard> => (await client.get<FleetDashboard>('/fleet/dashboard')).data,
  agentsPage: async (q: string, after: string, filters?: Partial<Record<'flag' | 'risk' | 'state' | 'lifecycle' | 'account', string>> & { mine?: boolean }): Promise<FleetAgentsPage> =>
    (await client.get<FleetAgentsPage>('/fleet/agents-page', { params: { q, after, ...filters } })).data,
  health: async (): Promise<FleetHealth> => (await client.get<FleetHealth>('/fleet/health')).data,
  summary: async (): Promise<FleetSummary> => (await client.get<FleetSummary>('/fleet/summary')).data,
  /** Answers 404 on an API that does not serve it; the fleet page then shows no such section. */
  posture: async (): Promise<FleetPosture | FleetPostureAccount[]> =>
    (await client.get<FleetPosture | FleetPostureAccount[]>('/fleet/posture')).data,
  /** Answers 404 on an API that does not serve it; the fleet page then shows no such section. */
  sharedAccounts: async (): Promise<SharedAccount[]> => (await client.get<SharedAccount[]>('/fleet/shared-accounts')).data,
};

// --- CloudWatch Omni hand-off ----------------------------------------------------------

/** An agent the CloudWatch Omni Context Graph observes in telemetry. Only agents are listed. */
export interface ObservedService {
  name: string;
  /** `SERVICE` or `RESOURCE`. Not displayed. */
  node_type?: string | null;
  /** Always `GEN_AI_AGENT`. Not displayed. */
  category?: string | null;
  /** The runtime ARN and the endpoint it was called through. Used only as a row key. */
  resource_id?: string | null;
  runtime_arn?: string | null;
  region?: string | null;
  last_observed_at?: string | null;
  /** For example `LOGS`, `METRICS`, `TRACES`. */
  signals?: string[] | null;
  /** True when the node is a registered agent's runtime. */
  registered?: boolean;
  /** True when the node is a runtime the inventory knows, registered or not. */
  detected?: boolean;
  /** `Agent.id` to link to, or null when it matches no agent in the inventory. */
  matched_agent_id?: string | null;
  /** The matched agent's inventory state, or `observed_only`: seen in telemetry and nowhere else. */
  inventory_state?: string | null;
  /** The Region of the CloudWatch Omni domain that observed it, and the account it belongs to. */
  omni_region?: string | null;
  account_alias?: string | null;
}

/** `GET /omni/observed-services`. */
export interface ObservedServices {
  checked_at?: string | null;
  /** How many hours of telemetry were looked at. */
  window_hours?: number | null;
  services: ObservedService[];
  /** The CloudWatch Omni domain these were read from, to link out to. */
  omni_url?: string | null;
  /** The CloudWatch Omni domains that were read. */
  domains?: OmniDomain[] | null;
  warnings?: string[] | null;
  /** What the list covers. Absent from an API that does not scope reads. */
  read_scope?: ReadScope | null;
}

export const omniApi = {
  /** `hours` is the telemetry window, 1 to 168. Without it the API uses 24. */
  observedServices: async (hours?: number): Promise<ObservedServices> =>
    (await client.get<ObservedServices>('/omni/observed-services', { params: hours ? { hours } : undefined })).data,
};

// --- Governance catalog (new in the portal) ----------------------------------------

/** One row of `GET /catalog/models`. */
export interface CatalogModel {
  model_id: string;
  provider: string;
  regions: string[];
  /** For example `approved`, `restricted`, `deprecated`. Rendered verbatim. */
  status: string;
}

/** One row of `GET /catalog/tools`: a tool record from the registry. */
export interface CatalogTool {
  tool_id: string;
  name: string;
  description?: string | null;
  owner?: string | null;
  cost_centre?: string | null;
  status: string;
  version?: string | null;
  target_arn?: string | null;
}

/** One published version of a golden path, with its support status computed by the API. */
export interface GoldenPathVersion {
  version: string;
  /** YYYY-MM-DD. */
  released?: string | null;
  /** YYYY-MM-DD, or null when no end of support is published. */
  supported_until?: string | null;
  /**
   * `supported`, `deprecated`, `unsupported`, or `not_released` before the release date. An
   * API that does not look at the release date sends one of the first three for such a version.
   */
  status: string;
  /** Never true on a version that is not released yet. */
  latest?: boolean;
  days_left?: number | null;
  notes?: string | null;
  /** Inventory agents that declare this version. */
  agents?: number | null;
}

export interface GoldenPath {
  /** The value a registration puts in `golden_path.name`. */
  name: string;
  title?: string | null;
  framework?: string | null;
  /** The `--kind` of `agenticai init`. */
  kind?: string | null;
  best_fit?: string | null;
  directory?: string | null;
  versions: GoldenPathVersion[];
}

export interface GoldenPathAdoption {
  agents_total: number;
  /**
   * Agents per class: `supported`, `deprecated`, `unsupported`, `not_released`, `not_in_catalog`,
   * `not_declared`. An older API sends no `not_released`.
   */
  by_class?: Record<string, number> | null;
  /** Agents on a version that is still supported, deprecated ones included. Never one that is not released yet. */
  on_supported_version?: number | null;
  /** Of all agents. Null when there is no agent. */
  share_of_all_pct?: number | null;
  /** Of the agents that declare a golden path. Null when none does. */
  share_of_declared_pct?: number | null;
  not_in_catalog?: { agent_id: string; name: string; declared?: { name?: string; version?: string } | null }[];
}

/** `GET /catalog/golden-paths`. */
export interface GoldenPathCatalog {
  generated_at?: string | null;
  paths: GoldenPath[];
  adoption?: GoldenPathAdoption | null;
  /** `declared`: what registrations state, not verified against what is deployed. */
  basis?: string | null;
  warnings?: string[];
  /** What the adoption counts cover. Absent from an API that does not scope reads. */
  read_scope?: ReadScope | null;
}

export const catalogApi = {
  models: async (): Promise<CatalogModel[]> => (await client.get<CatalogModel[]>('/catalog/models')).data,
  tools: async (): Promise<CatalogTool[]> => (await client.get<CatalogTool[]>('/catalog/tools')).data,
  /** Answers 404 on an API that does not serve the catalog; callers then fall back or say so. */
  goldenPaths: async (): Promise<GoldenPathCatalog> =>
    (await client.get<GoldenPathCatalog>('/catalog/golden-paths')).data,
};

// --- Billed cost (read from a snapshot that a scheduled collector writes) -----------------
//
// Neither read causes an AWS Cost Explorer request: the API serves what its collector stored.
// A figure that is `null` is not known, or cannot be attributed, and is never drawn as zero:
// zero is an amount that was read. Where the API sends a sentence (`detail`, `what_to_do`,
// `note`, `basis`, `lag_note`) the pages show that sentence.

/** One account with a cost reader, as the collector's last run left it. */
export interface CostAccount {
  /** The configured alias, else `account-` and the last four digits of the id. */
  account_alias?: string | null;
  /** The account id as the API masks it, to its last four digits. Never a full id. */
  account?: string | null;
  /**
   * `ok`, `role_missing`, `cost_explorer_denied`, `data_unavailable`, `error`, `not_reached`
   * (the run ended before it came to the account) or `not_collected` (no run has read it yet).
   * Another word is shown as not known.
   */
  state: string;
  /** The error code alone, with a state that has one. */
  error_code?: string | null;
  /** Why the state is what it is, as a sentence. Null for `ok`. */
  detail?: string | null;
  /** When this account was read. Null when it was not. */
  collected_at?: string | null;
  /** Null unless the state is `ok`. */
  month_to_date_usd?: number | null;
  previous_month_usd?: number | null;
  /** The cells configured for the account, as `tenant/agent/environment`. */
  cells?: string[] | null;
}

/** One cost allocation tag of the blueprint, and whether the payer account counts cost by it. */
export interface CostTag {
  /** `agent-id`, `tenant-id`, `application-id`, `cost-centre` or `environment`. */
  key: string;
  /** `active`, `inactive`, `not_seen` or `unknown`. Another word is shown as not known, never as active. */
  status: string;
  /** `payer` (the payer account says so), `inferred` (cost with a value of the tag came back) or `none`. */
  source?: string | null;
  /** What an operator can do about a tag that is not active, as a sentence. Null for an active tag. */
  what_to_do?: string | null;
  /** When the payer account activated the tag. Cost from before carries no value of it. Null unless it says. */
  active_since?: string | null;
  /** False for a tag that is reported with its status only: no figure is grouped by it. */
  grouped?: boolean | null;
}

/** How much of the cost of the current month carries a value of one tag. No figure unless the tag is active. */
export interface CostAllocation {
  tag_key?: string | null;
  /** False when the tag is not active: every figure is then null, which is not the same as zero. */
  available?: boolean | null;
  /** Cost that carries a value of the tag. */
  allocated_usd?: number | null;
  /** Cost that carries none. */
  unallocated_usd?: number | null;
  /**
   * Cost in tag groups that were not read, so that it is not known whether it carries a value.
   * It is in neither of the two figures above. Zero when every group was read.
   */
  not_read_usd?: number | null;
  /** `allocated_usd` as a share of the total. Null when the total is not above zero. */
  coverage_pct?: number | null;
}

/** The cost that carries one value of `agent-id` and one of `tenant-id` in one account. */
export interface CostAgentRow {
  agent_tag: string;
  /** Null: the cost carries no `tenant-id`. */
  tenant_tag?: string | null;
  account_alias?: string | null;
  /**
   * `Agent.id` of the one agent whose Runtime runs in that account with exactly these two tags.
   * Null when there is none, or more than one.
   */
  agent_ref?: string | null;
  month_to_date_usd?: number | null;
  previous_month_usd?: number | null;
  /** True for the row of an account that stands for the tagged cost beyond the rows that are kept. */
  folded?: boolean | null;
}

/** The cost that carries one value of a tag, over every account that was read. */
export interface CostRow {
  value: string;
  month_to_date_usd?: number | null;
  previous_month_usd?: number | null;
  /** True for the row that stands for the tagged cost beyond the rows that are kept. */
  folded?: boolean | null;
}

/** The AWS Budgets budget of one tenant in one environment, as far as it could be read. The portal never changes a budget. */
export interface CostBudget {
  name: string;
  account_alias?: string | null;
  tenant_id?: string | null;
  environment?: string | null;
  /** `ok`, `not_found`, `not_permitted` or `error`. Another word is shown as not known. */
  state: string;
  error_code?: string | null;
  limit_usd?: number | null;
  actual_usd?: number | null;
  forecast_usd?: number | null;
  /** `actual_usd` as a share of `limit_usd`. */
  used_pct?: number | null;
  /** The tag key the budget filters on, when it filters on exactly one. */
  filter_tag_key?: string | null;
  /** The status of that tag, as in `CostTag.status`. */
  filter_tag_status?: string | null;
  /** A sentence to show: why there are no figures, or what a figure does not count. */
  note?: string | null;
}

/** How many of the Runtimes the caller reads carry each tag. Read from the Runtimes, not from billing. */
export interface ResourceTagCoverage {
  /** Runtimes a cell reader read, so that their tags are known. */
  runtimes_readable?: number | null;
  /** Runtimes no cell reader read: their tags are not known. */
  runtimes_unreadable?: number | null;
  by_key?: Record<string, { tagged?: number | null; untagged?: number | null }> | null;
}

/**
 * `GET /cost/summary`: the cost of the fleet. Answered to a caller who holds the finops or the
 * platform role and reads the fleet; every other caller gets 403 with a sentence.
 */
export interface CostSummary {
  /**
   * `ok`, `stale` (older than twice the collector's interval), `never_collected`, `disabled` or
   * `snapshot_unreadable`. Another word is shown as not known.
   */
  state: string;
  /** Why the state is what it is, as a sentence. Null for `ok`. */
  detail?: string | null;
  /** When the last run of the collector finished. */
  collected_at?: string | null;
  /** How often the collector runs. */
  interval_hours?: number | null;
  /** The current and the previous month of the snapshot, as `YYYY-MM`. */
  month?: string | null;
  previous_month?: string | null;
  /** `USD`. */
  currency?: string | null;
  /** `UnblendedCost`. */
  metric?: string | null;
  /** The record types that are left out, for example `Credit`, `Refund`, `Tax`. */
  excludes?: string[] | null;
  /** The figures of the current month are an estimate. */
  estimated?: boolean | null;
  /** How far the figures can lag behind, as a sentence. */
  lag_note?: string | null;
  accounts?: CostAccount[] | null;
  /** Aliases of the accounts of configured cells that have no cost reader. */
  accounts_without_cost_reader?: string[] | null;
  tags?: CostTag[] | null;
  totals?: { month_to_date_usd?: number | null; previous_month_usd?: number | null } | null;
  /** By `agent`, `tenant`, `application` and `cost_centre`. */
  allocation?: Record<string, CostAllocation> | null;
  by_agent?: CostAgentRow[] | null;
  by_tenant?: CostRow[] | null;
  by_application?: CostRow[] | null;
  by_cost_centre?: CostRow[] | null;
  budgets?: CostBudget[] | null;
  /** Filled whatever the state: it is read from the Runtimes and needs no cost reader. */
  resource_tag_coverage?: ResourceTagCoverage | null;
  /** True when more tag groups exist than were read, or than are kept as rows. */
  truncated?: boolean | null;
  warnings?: string[] | null;
  /** What the answer covers. Always the fleet: a caller who reads by tenant is refused. */
  read_scope?: ReadScope | null;
}

/** `GET /cost/agents/{id}`: the billed cost of one agent, with the state that says what the figures mean. */
export interface AgentCost {
  agent_id?: string | null;
  /**
   * `ok`, `no_spend`, `disabled`, `never_collected`, `snapshot_unreadable`, `no_runtime`,
   * `runtime_not_read`, `no_cost_reader`, `account_unreadable`, `not_attributable` (the cost
   * under the Runtime's tags could be another tenant's, so the caller is not shown it),
   * `untagged`, `tag_not_active` or `tag_status_unknown`. Only `ok` carries figures. Another
   * word is shown as not known.
   */
  state: string;
  /** What the answer rests on, as a sentence to show. With `ok` it can say that other Runtimes carry the same tags. */
  detail?: string | null;
  /** When the agent's account was read. Null when it was not. */
  collected_at?: string | null;
  /** True when the figures are older than twice the collector's interval. */
  stale?: boolean | null;
  /** The two tags the cost is attributed by, with their values on the agent's Runtime. */
  tag?: { key?: string | null; value?: string | null } | null;
  tenant_tag?: { key?: string | null; value?: string | null } | null;
  /** The current and the previous month, as `YYYY-MM`. */
  month?: string | null;
  previous_month?: string | null;
  month_to_date_usd?: number | null;
  previous_month_usd?: number | null;
  /** The last 30 days, oldest first. Empty without figures. */
  daily?: { date: string; usd?: number | null }[] | null;
  /** The budget of the agent's tenant in its environment. Null when there is none to name. */
  budget?: CostBudget | null;
  /** What the figure covers, as a sentence. */
  basis?: string | null;
  /** How far the figures can lag behind, as a sentence. */
  lag_note?: string | null;
  /**
   * How many other Runtimes the caller reads carry the same two tags in the same account: the
   * figure is of all of them, and `detail` says so. Null when the agent's tags are not known.
   */
  tag_shared_with?: number | null;
}

export const costApi = {
  /**
   * Answers 403 with a sentence to a caller who is not shown the fleet's cost, and 404 on an
   * API that does not serve it (`isRouteNotServed`).
   */
  summary: async (): Promise<CostSummary> => (await client.get<CostSummary>('/cost/summary')).data,
  /**
   * Answers 404 on an API that does not serve it (`isRouteNotServed`), and, with a sentence of
   * the API's own, for an agent the caller is not shown. The two are told apart.
   */
  agent: async (agentId: string): Promise<AgentCost> =>
    (await client.get<AgentCost>(`/cost/agents/${encodeURIComponent(agentId)}`)).data,
};
