/**
 * Gateway model pricing contract tests.
 *
 * Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
 * SPDX-License-Identifier: MIT-0
 */
import { gatewayModelPrice, type GatewayModelServiceTier } from "./gateway-model-pricing";

describe("gatewayModelPrice", () => {
  it.each([
    ["us-east-1", 0.00015, 0.0006],
    ["us-west-2", 0.00015, 0.0006],
    ["eu-west-1", 0.00018, 0.0007],
  ])("pins gpt-oss-120b standard pricing in %s", (region, input, output) => {
    expect(
      gatewayModelPrice(
        region,
        "agenticai-inference-nonprod-bedrock/openai.gpt-oss-120b",
      ),
    ).toEqual({
      inputUsdPer1kTokens: input,
      outputUsdPer1kTokens: output,
      effectiveDate: "2026-09-26",
    });
    expect(gatewayModelPrice(region, "openai.gpt-oss-120b", "standard")).toEqual(
      gatewayModelPrice(region, "openai.gpt-oss-120b"),
    );
  });

  it("pins only the reviewed Ireland gpt-oss-120b Priority price", () => {
    expect(
      gatewayModelPrice(
        "eu-west-1",
        "agenticai-inference-nonprod-bedrock/openai.gpt-oss-120b",
        "priority",
      ),
    ).toEqual({
      inputUsdPer1kTokens: 0.000315,
      outputUsdPer1kTokens: 0.001225,
      reviewedDate: "2026-11-30",
    });
  });

  it("pins the reviewed Ireland gpt-oss-20b Priority price through a target alias", () => {
    const expected = {
      inputUsdPer1kTokens: 0.00014,
      outputUsdPer1kTokens: 0.0006125,
      reviewedDate: "2026-12-01",
    };
    expect(
      gatewayModelPrice(
        "eu-west-1",
        "agenticai-workload-test-nonprod-bedrock/openai.gpt-oss-20b",
        "priority",
      ),
    ).toEqual(expected);
    expect(gatewayModelPrice("eu-west-1", "openai.gpt-oss-20b", "priority")).toEqual(
      expected,
    );
  });

  it.each([
    ["us-east-1", "openai.gpt-oss-120b"],
    ["us-west-2", "openai.gpt-oss-120b"],
    ["us-east-1", "openai.gpt-oss-20b"],
    ["us-west-2", "openai.gpt-oss-20b"],
    ["eu-central-1", "openai.gpt-oss-20b"],
    ["eu-west-1", "openai.unknown"],
    ["eu-central-1", "openai.gpt-oss-120b"],
    ["eu-west-1", "constructor"],
    ["__proto__", "openai.gpt-oss-120b"],
  ])("refuses an unreviewed Priority pair %s / %s", (region, modelId) => {
    expect(() => gatewayModelPrice(region, modelId, "priority")).toThrow(
      /No reviewed priority Mantle price/,
    );
  });

  it.each(["economy", "PRIORITY", "", null])("refuses invalid tier %s", (tier) => {
    expect(() =>
      gatewayModelPrice(
        "eu-west-1",
        "openai.gpt-oss-120b",
        tier as GatewayModelServiceTier,
      ),
    ).toThrow(/Unsupported Mantle service tier/);
  });

  it.each([
    ["eu-west-1", "openai.gpt-oss-20b"],
    ["eu-west-1", "openai.unknown"],
    ["eu-central-1", "openai.gpt-oss-120b"],
    ["eu-west-1", "constructor"],
    ["__proto__", "openai.gpt-oss-120b"],
  ])("fails closed for %s / %s", (region, modelId) => {
    expect(() => gatewayModelPrice(region, modelId)).toThrow(
      /No reviewed standard Mantle price/,
    );
  });
});
