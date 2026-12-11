/*
 * Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
 * SPDX-License-Identifier: MIT-0
 */
import { PORTAL_ONBOARDING_PATH_TEMPLATE_PATTERN, resolvePortalOnboardingRepository } from "./portal-web-construct";

/**
 * The onboarding repository block is a deployment's configuration. Its
 * address and its path template are read in one pass, without a regular
 * expression whose time grows with the square of the text. These tests hold
 * that reading to what the patterns it replaced accepted, and to nothing
 * more.
 */
describe("the onboarding repository block is read in one pass", () => {
  const REPOSITORY = {
    provider: "github",
    webUrl: "https://github.example.com/example-org/agent-onboarding",
    branch: "main",
    pathTemplate: "onboarding/{tenantId}/{agentId}.json",
  };
  const TEMPLATE_PROBLEM = "pathTemplate must be a relative path that contains {agentId}";
  const ADDRESS_PROBLEM = "webUrl must be";

  /** What the resolver makes of a block: the checked block, or the sentence it refuses with. */
  const resolved = (block: unknown): { block?: ReturnType<typeof resolvePortalOnboardingRepository>; refused: string } => {
    try {
      return { block: resolvePortalOnboardingRepository(block), refused: "" };
    } catch (error) {
      return { refused: (error as Error).message };
    }
  };

  /** The rule for a path template as it was written with patterns. Applied to this file's own texts only. */
  const usableAsItWas = (value: string): boolean => {
    const names = [...value.matchAll(/\{([^}]*)\}/g)].map((match) => match[1]);
    return (
      PORTAL_ONBOARDING_PATH_TEMPLATE_PATTERN.test(value) &&
      !value.split("/").some((part) => part === "." || part === "..") &&
      !/[{}]/.test(value.replace(/\{[^}]*\}/g, "")) &&
      names.every((name) => name === "tenantId" || name === "agentId") &&
      names.includes("agentId")
    );
  };

  /** Every text made of up to `longest` of the pieces, the empty text included. */
  const textsOf = (pieces: readonly string[], longest: number): string[] => {
    const texts = [""];
    let grown = [""];
    for (let length = 1; length <= longest; length += 1) {
      grown = grown.flatMap((text) => pieces.map((piece) => text + piece));
      texts.push(...grown);
    }
    return texts;
  };

  it("accepts the path templates the patterns accepted, and no other", () => {
    // Braces alone and in pairs, the two names inside and outside braces, and what separates path segments.
    const pieces = ["{", "}", "agentId", "tenantId", "{agentId}", "{tenantId}", "/", ".", "x"];
    const texts = textsOf(pieces, 5);
    expect(texts.length).toBe(66430);
    const differing: string[] = [];
    let accepted = 0;
    for (const text of texts) {
      const answer = resolved({ ...REPOSITORY, pathTemplate: text });
      const usable = answer.block !== undefined;
      if (usable) {
        accepted += 1;
        if (answer.block?.pathTemplate !== text) differing.push(text);
      } else if (!answer.refused.includes(TEMPLATE_PROBLEM)) {
        differing.push(text);
      }
      if (usable !== usableAsItWas(text)) differing.push(text);
    }
    expect(differing).toEqual([]);
    // Both outcomes are in the set, so the comparison says something.
    expect(accepted).toBeGreaterThan(1000);
    expect(accepted).toBeLessThan(texts.length / 2);
  });

  it("refuses a brace without its partner and a name that is not one of the two, as before", () => {
    for (const pathTemplate of [
      "onboarding/{agentId",
      "onboarding/agentId}",
      "onboarding/}{agentId}",
      "onboarding/{agentId}{",
      "onboarding/{agentId}}",
      "onboarding/{{agentId}}",
      "onboarding/{tenantId{agentId}}",
      "onboarding/{}/{agentId}",
      "onboarding/{agent}/{agentId}",
      "onboarding/{AgentId}",
      "onboarding/{tenantId}.json",
    ]) {
      expect([pathTemplate, usableAsItWas(pathTemplate)]).toEqual([pathTemplate, false]);
      expect(resolved({ ...REPOSITORY, pathTemplate }).refused).toContain(TEMPLATE_PROBLEM);
    }
    // Twins: the same shapes with every brace closed and only the two names.
    for (const pathTemplate of ["{agentId}", "onboarding/{agentId}.json", "{tenantId}/{agentId}/{agentId}.json", "a.{agentId}-{tenantId}_b"]) {
      expect([pathTemplate, usableAsItWas(pathTemplate)]).toEqual([pathTemplate, true]);
      expect(resolved({ ...REPOSITORY, pathTemplate }).block?.pathTemplate).toBe(pathTemplate);
    }
  });

  it("drops the slashes at the end of the address and no other, as the pattern did", () => {
    for (const slashes of [0, 1, 2, 3, 50]) {
      const webUrl = REPOSITORY.webUrl + "/".repeat(slashes);
      expect(webUrl.replace(/\/+$/, "")).toBe(REPOSITORY.webUrl);
      expect(resolved({ ...REPOSITORY, webUrl }).block?.webUrl).toBe(REPOSITORY.webUrl);
    }
    // Space around the address is dropped first, then the slashes.
    expect(resolved({ ...REPOSITORY, webUrl: `  ${REPOSITORY.webUrl}//  ` }).block?.webUrl).toBe(REPOSITORY.webUrl);
    // A slash that is not at the end stays, and such an address is no repository page.
    for (const webUrl of [
      "https://github.example.com//example-org/agent-onboarding",
      "https://github.example.com/example-org//agent-onboarding",
      "https://github.example.com/example-org/agent-onboarding/ /",
    ]) {
      expect(resolved({ ...REPOSITORY, webUrl }).refused).toContain(ADDRESS_PROBLEM);
    }
    // Nothing but slashes is no address.
    expect(resolved({ ...REPOSITORY, webUrl: "////" }).refused).toContain(ADDRESS_PROBLEM);
  });

  it("answers for a very long value at once", () => {
    // Each of these made the pattern it was read with try every position of the text: with a million
    // characters that is far more work than this test's time limit allows. Read in one pass, each is
    // answered in a few milliseconds. The limit is the test runner's own.
    const many = 1_000_000;
    expect(resolved({ ...REPOSITORY, pathTemplate: "{".repeat(many) }).refused).toContain(TEMPLATE_PROBLEM);
    expect(resolved({ ...REPOSITORY, pathTemplate: `${"{x".repeat(many / 2)}/{agentId}` }).refused).toContain(TEMPLATE_PROBLEM);
    expect(resolved({ ...REPOSITORY, pathTemplate: `{agentId}${"}".repeat(many)}` }).refused).toContain(TEMPLATE_PROBLEM);
    expect(resolved({ ...REPOSITORY, webUrl: `${REPOSITORY.webUrl}${"/".repeat(many)}x` }).refused).toContain(ADDRESS_PROBLEM);
    expect(resolved({ ...REPOSITORY, webUrl: `https://github.example.com${"/".repeat(many)}x/y` }).refused).toContain(ADDRESS_PROBLEM);
    expect(resolved({ ...REPOSITORY, webUrl: REPOSITORY.webUrl + "/".repeat(many) }).block?.webUrl).toBe(REPOSITORY.webUrl);
  });
});
