/**
 * Bedrock Mantle token prices used by the generated-agent evaluation gate.
 * Values are USD per 1,000 tokens from reviewed AWS Price List snapshots.
 * Unknown model/Region/service-tier combinations fail closed so a price change
 * or model expansion cannot silently under-report evaluation cost.
 *
 * Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
 * SPDX-License-Identifier: MIT-0
 */
export interface GatewayModelPrice {
  readonly inputUsdPer1kTokens: number;
  readonly outputUsdPer1kTokens: number;
  readonly effectiveDate?: string;
  readonly reviewedDate?: string;
}

export type GatewayModelServiceTier = "standard" | "priority";

const GPT_OSS_120B = "openai.gpt-oss-120b";
const GPT_OSS_20B = "openai.gpt-oss-20b";
const EFFECTIVE_DATE = "2026-09-26";

export const GATEWAY_MODEL_PRICES: Readonly<
  Record<string, Readonly<Record<string, GatewayModelPrice>>>
> = {
  "us-east-1": {
    [GPT_OSS_120B]: {
      inputUsdPer1kTokens: 0.00015,
      outputUsdPer1kTokens: 0.0006,
      effectiveDate: EFFECTIVE_DATE,
    },
  },
  "us-west-2": {
    [GPT_OSS_120B]: {
      inputUsdPer1kTokens: 0.00015,
      outputUsdPer1kTokens: 0.0006,
      effectiveDate: EFFECTIVE_DATE,
    },
  },
  "eu-west-1": {
    [GPT_OSS_120B]: {
      inputUsdPer1kTokens: 0.00018,
      outputUsdPer1kTokens: 0.0007,
      effectiveDate: EFFECTIVE_DATE,
    },
  },
} as const;

// Reviewed Ireland Priority prices only; each row records its retrieval date.
// Feed records expose no effectiveDate. Other Regions must not inherit Standard prices.
const GATEWAY_MODEL_PRIORITY_PRICES: Readonly<
  Record<string, Readonly<Record<string, GatewayModelPrice>>>
> = {
  "eu-west-1": {
    [GPT_OSS_120B]: {
      inputUsdPer1kTokens: 0.000315,
      outputUsdPer1kTokens: 0.001225,
      reviewedDate: "2026-11-30",
    },
    [GPT_OSS_20B]: {
      inputUsdPer1kTokens: 0.00014,
      outputUsdPer1kTokens: 0.0006125,
      reviewedDate: "2026-12-01",
    },
  },
};

export function gatewayModelPrice(
  region: string,
  targetQualifiedModelId: string,
  serviceTier: GatewayModelServiceTier = "standard",
): GatewayModelPrice {
  if (serviceTier !== "standard" && serviceTier !== "priority") {
    throw new Error(`Unsupported Mantle service tier: ${serviceTier}.`);
  }
  const modelId = targetQualifiedModelId.split("/").at(-1) ?? "";
  const prices = serviceTier === "priority"
    ? GATEWAY_MODEL_PRIORITY_PRICES
    : GATEWAY_MODEL_PRICES;
  const regionalPrices = Object.hasOwn(prices, region) ? prices[region] : undefined;
  const price = regionalPrices && Object.hasOwn(regionalPrices, modelId)
    ? regionalPrices[modelId]
    : undefined;
  if (!price) {
    throw new Error(
      `No reviewed ${serviceTier} Mantle price for ${modelId || "<empty>"} in ${region}.`,
    );
  }
  return price;
}
