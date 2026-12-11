// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { createContext, useContext } from 'react';
import type { OnboardingRepository } from './runtimeConfig';

/** Feature switches from the runtime configuration, for components that only need to read them. */
export interface PortalFeatures {
  /** True when the governed registration and approval screens are enabled. */
  governedActions: boolean;
  /** The repository that receives onboarding descriptors, when the deployment names a usable one. */
  onboardingRepository?: OnboardingRepository;
  /** Why the repository the deployment names cannot be used, when it names one that cannot. */
  onboardingRepositoryProblems?: string[];
  /** True when the deployment collects billed cost: the menu then offers the Cost page to the roles that may read it. */
  cost?: boolean;
  /** True when a function of the deployment takes a release decision: the Release evidence view then offers one on a waiting production approval. */
  releaseApproval?: boolean;
  /** True when the deployment takes change proposals: the Proposals page exists, and the pages that lead to it say so. */
  changeProposals?: boolean;
}

const FeaturesContext = createContext<PortalFeatures>({ governedActions: false });

export const FeaturesProvider = FeaturesContext.Provider;

export function useFeatures(): PortalFeatures {
  return useContext(FeaturesContext);
}
