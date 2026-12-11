// SPDX-License-Identifier: Apache-2.0
// Derived from Agentic Governance Platform (Apache-2.0); modified for the Agent Factory Portal.
import { lazy, Suspense, type ReactNode } from 'react';
import { BrowserRouter as Router, Routes, Route, Navigate, Link } from 'react-router-dom';
import { useAuth } from './auth/AuthContext';
import { AUTH_CALLBACK_PATH } from './auth/authShape';
import { signInLabel, type AuthProviderComponent } from './auth/providerSelection';
import SignInPage from './auth/SignInPage';
import type { RuntimeConfig } from './config/runtimeConfig';
import { FeaturesProvider } from './config/features';
import { UserProvider, useUser } from './contexts/UserContext';
import { PROFILE_GATE_REASON, PROFILE_GATE_TITLE, profileGateCause } from './contexts/profileGateView';
import Sidebar from './components/Sidebar';
import Fleet from './components/Fleet';
import ReleaseEvidence from './components/ReleaseEvidence';
import AgentsList from './components/governance/AgentsList';
import ToolGateways from './components/governance/ToolGateways';
import McpServerDetail from './components/governance/McpServerDetail';
import GovernanceCatalog from './components/catalog/GovernanceCatalog';
import GoldenPaths from './components/developer/GoldenPaths';
import MyAgents from './components/developer/MyAgents';
import PageErrorBoundary from './components/shared/PageBoundary';
import ScopeNotice from './components/shared/ScopeNotice';
import { CARD, Loading, Page } from './components/shared/ui';

// The charting and graph libraries are large; screens that use them load on first visit.
const Observability = lazy(() => import('./components/Observability'));
const AgentDetail = lazy(() => import('./components/governance/AgentDetail'));
const GovernanceGraph = lazy(() => import('./components/governance/GovernanceGraph'));

// The onboarding intake builds its result in the browser; it is loaded when first opened.
const Onboarding = lazy(() => import('./onboarding/Onboarding'));

// The in-app guide is text that most visits never open; it is loaded when first opened.
const Documentation = lazy(() => import('./components/Documentation'));

// The fleet's billed cost is a page of two roles; it is loaded when first opened.
const CostOverview = lazy(() => import('./components/cost/CostOverview'));

// Governed registration and approval. These imports run only when a route below renders, and
// the routes exist only when `features.governedActions` is true.
const GovernedActions = lazy(() => import('./actions/GovernedActions'));
const Approvals = lazy(() => import('./actions/GovernedActions').then((m) => ({ default: m.Approvals })));
// Change proposals: one more governed action, with a switch of its own. The import runs only
// when its route renders, and the route exists only when both switches are on.
const Proposals = lazy(() => import('./actions/Proposals'));

function RouteFallback() {
  return (
    <Page>
      <Loading label="Loading…" />
    </Page>
  );
}

function NotFound() {
  return (
    <Page>
      <h1 className="text-2xl font-semibold text-slate-900">Page not found</h1>
      <p className="text-sm text-slate-600 mt-2">
        That address is not part of the portal.{' '}
        <Link to="/" className="text-blue-700 hover:underline">Back to the fleet</Link>.
      </p>
    </Page>
  );
}

const PRIMARY = 'px-3.5 py-1.5 rounded-lg bg-blue-700 text-white text-sm font-medium hover:bg-blue-800';
const SECONDARY = 'px-3.5 py-1.5 rounded-lg bg-white border border-slate-300 text-slate-700 text-sm font-medium hover:bg-slate-50';

/** Shown while the session or the profile is being read. */
function StartingUp() {
  return (
    <div className="min-h-screen flex items-center justify-center bg-slate-50">
      <div className="text-slate-600 text-sm" role="status">Loading…</div>
    </div>
  );
}

/**
 * Renders the portal only once `/users/me` has answered. The role decides what every page
 * offers, so a page drawn without it would say an authority is not held when it is only not
 * known. The provider has already read again twice before `error` is set.
 *
 * The failure is one card: why the read failed, on a line of its own, then why nothing else
 * is shown, then the two ways on, side by side.
 */
function ProfileGate({ children }: { children: ReactNode }) {
  const { user, isLoading, error, reload } = useUser();
  const { signOut } = useAuth();
  if (user) return <>{children}</>;
  if (isLoading) return <StartingUp />;
  return (
    <main className="min-h-screen flex items-center justify-center bg-slate-50 p-6">
      <div className={`${CARD} border-red-200/70 p-6 max-w-lg w-full`} role="alert">
        <h1 className="text-sm font-semibold text-red-700">{PROFILE_GATE_TITLE}</h1>
        <p className="text-sm text-slate-700 mt-1">{profileGateCause(error)}</p>
        <p className="text-sm text-slate-600 mt-1">{PROFILE_GATE_REASON}</p>
        <div className="mt-4 flex flex-wrap items-center gap-2">
          <button type="button" className={PRIMARY} onClick={reload}>Retry</button>
          <button type="button" className={SECONDARY} onClick={() => void signOut()}>Sign out</button>
        </div>
      </div>
    </main>
  );
}

function AuthGate({ config }: { config: RuntimeConfig }) {
  const { isAuthenticated, isLoading, postSignInPath } = useAuth();

  if (isLoading) return <StartingUp />;

  // The sign-in is worded by the configuration: for the provider by name, or for the
  // organization's own sign-in in a deployment that federates.
  if (!isAuthenticated) return <SignInPage environment={config.environment} signInLabel={signInLabel(config)} />;
  const governedActions = config.features.governedActions;
  // Each needs governed actions: the configuration carries neither without them.
  const releaseApproval = governedActions && config.features.releaseApproval === true;
  const changeProposals = governedActions && config.features.changeProposals === true;

  return (
    <UserProvider>
      <ProfileGate>
      <FeaturesProvider
        value={{
          governedActions,
          onboardingRepository: config.onboardingRepository,
          onboardingRepositoryProblems: config.onboardingRepositoryProblems,
          cost: config.features.cost === true,
          releaseApproval,
          changeProposals,
        }}
      >
      <a href="#main-content" className="skip-link">Skip to main content</a>
      <div className="h-screen flex overflow-hidden">
        <Sidebar environment={config.environment} />
        <main id="main-content" tabIndex={-1} className="flex-1 overflow-y-auto relative outline-none">
          <div className="portal-backdrop fixed inset-0 pointer-events-none z-0" aria-hidden="true" />
          {/* A column, so that the notice takes its own height and the page keeps the rest. */}
          <div className="relative h-full flex flex-col">
            {/* Shown only to a caller whose reads are scoped to some tenants. */}
            <ScopeNotice />
            <div className="relative flex-1 min-h-0">
            {/* A page whose file cannot be fetched, or that fails while it is drawn, takes only the page area with it. */}
            <PageErrorBoundary>
            <Suspense fallback={<RouteFallback />}>
            <Routes>
              {/* Developer experience: three screens that only read */}
              <Route path="/my-agents" element={<MyAgents />} />
              <Route path="/golden-paths" element={<GoldenPaths />} />
              <Route path="/onboarding" element={<Onboarding />} />
              {/* Assurance and operations */}
              <Route path="/" element={<Fleet />} />
              <Route path="/agents" element={<AgentsList />} />
              <Route path="/agents/:id" element={<AgentDetail />} />
              <Route path="/tool-gateways" element={<ToolGateways />} />
              <Route path="/tool-gateways/:id" element={<McpServerDetail />} />
              <Route path="/access-graph" element={<GovernanceGraph />} />
              <Route path="/observability" element={<Observability />} />
              {/* Listed in the menu for the finops and platform roles; the API answers every other role with a refusal, which the page shows. */}
              <Route path="/cost" element={<CostOverview />} />
              <Route path="/release-evidence" element={<ReleaseEvidence />} />
              <Route path="/release-evidence/:agentId" element={<ReleaseEvidence />} />
              {/* Platform control */}
              <Route path="/catalog" element={<Navigate to="/catalog/agents" replace />} />
              <Route path="/catalog/:section" element={<GovernanceCatalog />} />
              {governedActions && <Route path="/registrations/*" element={<GovernedActions />} />}
              {governedActions && <Route path="/approvals" element={<Approvals />} />}
              {changeProposals && <Route path="/proposals/*" element={<Proposals />} />}
              {/* Resources */}
              <Route path="/docs" element={<Documentation />} />
              {/* The sign-in redirect lands here; the provider has already consumed it. */}
              <Route path={AUTH_CALLBACK_PATH} element={<Navigate to={postSignInPath} replace />} />
              <Route path="*" element={<NotFound />} />
            </Routes>
            </Suspense>
            </PageErrorBoundary>
            </div>
          </div>
        </main>
      </div>
      </FeaturesProvider>
      </ProfileGate>
    </UserProvider>
  );
}

export default function App({ config, AuthProvider }: { config: RuntimeConfig; AuthProvider: AuthProviderComponent }) {
  return (
    <AuthProvider>
      <Router>
        <AuthGate config={config} />
      </Router>
    </AuthProvider>
  );
}
