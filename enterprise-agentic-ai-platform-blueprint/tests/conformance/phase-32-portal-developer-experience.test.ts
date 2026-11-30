/**
 * Phase 32 conformance — Agent Factory Portal: the golden-path catalog, "my
 * agents" and the onboarding repository.
 *
 * `blueprints/golden-paths.json` is the one place where the blueprint
 * publishes the versions and support windows of its golden paths. The portal
 * API puts that file in its package and serves it; nothing else reads it. This
 * suite pins:
 *   - the manifest lists exactly the golden paths under `blueprints/`, each
 *     under the name of its directory;
 *   - it names them as README section 7 does: the same five, in the same
 *     order, with the same framework and best fit;
 *   - every `kind` is one the developer CLI scaffolds, and each is used once;
 *   - it is valid against the schema the portal API publishes for it, and the
 *     API's own reader accepts it;
 *   - every version has a release date that is a day of the calendar, and no
 *     end of support that the owner did not publish;
 *   - "my agents" reads the newest execution of a cell's Workload pipeline
 *     with the two CodePipeline reads the read role already holds for the
 *     pipelines the cells name, and no other;
 *   - the repository that receives onboarding descriptors reaches the web
 *     application through `config.json` only, is absent unless a deployment
 *     names one, gives the portal no credential, role or permission, and is
 *     refused at synthesis when the web application would not use it.
 *
 * Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
 * SPDX-License-Identifier: MIT-0
 */
import { spawnSync } from "node:child_process";
import * as fs from "fs";
import * as os from "os";
import * as path from "path";
import { App as CdkApp, Stack } from "aws-cdk-lib";
import { Template } from "aws-cdk-lib/assertions";

import {
  PORTAL_API_PIPELINE_ACTIONS,
  PORTAL_ONBOARDING_BRANCH_DEFAULT,
  PORTAL_ONBOARDING_BRANCH_PATTERN,
  PORTAL_ONBOARDING_PATH_TEMPLATE_DEFAULT,
  PORTAL_ONBOARDING_PATH_TEMPLATE_PATTERN,
  PortalCell,
  portalStackName,
  resolvePortalOnboardingRepository,
} from "@agenticai/agent-factory-portal";
import {
  AgentFactoryPortalStack,
  type AgentFactoryPortalStackProps,
} from "../../apps/platform-account/lib/agent-factory-portal-stack";
import { addAgentFactoryPortalStage } from "../../apps/platform-account/lib/agent-factory-portal-stages";
import { appWritingUnder } from "./fixtures/scratch-app";

const BLUEPRINT = path.join(__dirname, "..", "..");
const BLUEPRINTS = path.join(BLUEPRINT, "blueprints");
const MANIFEST = path.join(BLUEPRINTS, "golden-paths.json");
const PORTAL_API = path.join(BLUEPRINT, "apps", "agent-factory-portal", "api");
const SCHEMA = path.join(PORTAL_API, "schemas", "golden-paths-1.0.json");
const READER = path.join(PORTAL_API, "portal_api", "golden_paths.py");

const scratch = fs.mkdtempSync(path.join(os.tmpdir(), "portal-developer-conformance-"));
// Every App of this suite writes its cloud assembly under `scratch`, which is removed when the
// suite ends (see fixtures/scratch-app.ts for why).
const App = appWritingUnder(scratch);
type App = CdkApp;
afterAll(() => fs.rmSync(scratch, { recursive: true, force: true }));

type Version = { version: string; released: string; supportedUntil?: string | null; deprecated?: boolean; notes?: string };
type GoldenPath = {
  name: string;
  title: string;
  framework: string;
  kind: string;
  bestFit: string;
  directory: string;
  versions: Version[];
};
type Manifest = { schema: string; paths: GoldenPath[] };

const manifest = JSON.parse(fs.readFileSync(MANIFEST, "utf8")) as Manifest;
const copyOf = (value: Manifest): Manifest => JSON.parse(JSON.stringify(value)) as Manifest;

/** The golden paths the repository holds: the directories under `blueprints/`. */
function blueprintDirectories(): string[] {
  return fs
    .readdirSync(BLUEPRINTS, { withFileTypes: true })
    .filter((entry) => entry.isDirectory())
    .map((entry) => entry.name)
    .sort();
}

/** The kinds `agenticai init` scaffolds, read from the developer CLI's own source. */
function scaffoldKinds(): string[] {
  const source = fs.readFileSync(path.join(BLUEPRINT, "packages", "developer-cli", "src", "init.ts"), "utf8");
  const union = /export type ScaffoldKind =([^;]+);/.exec(source);
  expect(union).not.toBeNull();
  return [...union![1].matchAll(/"([a-z-]+)"/g)].map((match) => match[1]);
}

/** The golden-path table of README section 7, row by row. */
function readmeGoldenPaths(): Array<{ name: string; framework: string; bestFit: string }> {
  const readme = fs.readFileSync(path.join(BLUEPRINT, "README.md"), "utf8");
  const start = readme.indexOf("\n## 7. Golden paths for engineering teams");
  expect(start).toBeGreaterThan(-1);
  const section = readme.slice(start, readme.indexOf("\n## ", start + 1));
  return [...section.matchAll(/^\| `([A-Za-z0-9._-]+)`\s*\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|[^|]*\|$/gm)].map((row) => ({
    name: row[1],
    framework: row[2],
    bestFit: row[3],
  }));
}

/**
 * What is wrong with a manifest as the catalog of these directories and these
 * scaffold kinds. Empty when nothing is.
 */
function catalogProblems(candidate: Manifest, directories: readonly string[], kinds: readonly string[]): string[] {
  const problems: string[] = [];
  const names = candidate.paths.map((item) => item.name);
  for (const name of new Set(names.filter((name, index) => names.indexOf(name) !== index))) {
    problems.push(`${name} is listed twice`);
  }
  for (const directory of directories) {
    if (!names.includes(directory)) problems.push(`blueprints/${directory} is not in the manifest`);
  }
  const usedKinds: string[] = [];
  for (const item of candidate.paths) {
    if (!directories.includes(item.name)) problems.push(`${item.name} has no directory under blueprints/`);
    if (item.directory !== `blueprints/${item.name}`) problems.push(`${item.name} names the directory ${item.directory}`);
    if (!kinds.includes(item.kind)) problems.push(`${item.name} has the kind ${item.kind}, which the developer CLI does not scaffold`);
    if (usedKinds.includes(item.kind)) problems.push(`${item.name} has the kind ${item.kind}, which another golden path has`);
    usedKinds.push(item.kind);
  }
  return problems;
}

type Json = Record<string, unknown>;

/**
 * What is wrong with a value against a JSON Schema that uses only the
 * keywords of the golden-path schema. A keyword this check does not know is
 * itself a problem, so the schema cannot grow past the check unseen.
 */
function schemaProblems(schema: Json, value: unknown, at = "$"): string[] {
  const known = [
    "$schema",
    "$id",
    "title",
    "description",
    "type",
    "const",
    "enum",
    "pattern",
    "minLength",
    "maxLength",
    "minItems",
    "maxItems",
    "required",
    "additionalProperties",
    "properties",
    "items",
  ];
  const problems = Object.keys(schema)
    .filter((keyword) => !known.includes(keyword))
    .map((keyword) => `${at}: the schema uses '${keyword}', which this check does not know`);
  const typeOf = (candidate: unknown): string =>
    candidate === null ? "null" : Array.isArray(candidate) ? "array" : typeof candidate;
  const types = schema.type === undefined ? [] : [schema.type].flat();
  if (types.length > 0 && !types.includes(typeOf(value))) {
    return [...problems, `${at}: is ${typeOf(value)}, not ${types.join(" or ")}`];
  }
  if ("const" in schema && value !== schema.const) problems.push(`${at}: is not ${JSON.stringify(schema.const)}`);
  if (Array.isArray(schema.enum) && !schema.enum.includes(value)) problems.push(`${at}: is not one of ${schema.enum.join(", ")}`);
  if (typeof value === "string") {
    const length = [...value].length;
    if (typeof schema.pattern === "string" && !new RegExp(schema.pattern).test(value)) problems.push(`${at}: does not match ${schema.pattern}`);
    if (typeof schema.minLength === "number" && length < schema.minLength) problems.push(`${at}: is shorter than ${schema.minLength}`);
    if (typeof schema.maxLength === "number" && length > schema.maxLength) problems.push(`${at}: is longer than ${schema.maxLength}`);
  }
  if (Array.isArray(value)) {
    if (typeof schema.minItems === "number" && value.length < schema.minItems) problems.push(`${at}: has fewer than ${schema.minItems} items`);
    if (typeof schema.maxItems === "number" && value.length > schema.maxItems) problems.push(`${at}: has more than ${schema.maxItems} items`);
    if (schema.items) value.forEach((item, index) => problems.push(...schemaProblems(schema.items as Json, item, `${at}[${index}]`)));
  }
  if (typeOf(value) === "object") {
    const object = value as Json;
    const properties = (schema.properties ?? {}) as Record<string, Json>;
    for (const name of (schema.required ?? []) as string[]) {
      if (!(name in object)) problems.push(`${at}: has no ${name}`);
    }
    for (const [name, member] of Object.entries(object)) {
      if (name in properties) problems.push(...schemaProblems(properties[name], member, `${at}.${name}`));
      else if (schema.additionalProperties === false) problems.push(`${at}: has ${name}, which the schema does not allow`);
    }
  }
  return problems;
}

/** A day of the calendar, written YYYY-MM-DD. */
function isCalendarDay(text: string): boolean {
  if (!/^[0-9]{4}-[0-9]{2}-[0-9]{2}$/.test(text)) return false;
  const day = new Date(`${text}T00:00:00Z`);
  return !Number.isNaN(day.getTime()) && day.toISOString().slice(0, 10) === text;
}

describe("Phase 32 — the golden-path manifest is the catalog of the blueprint's golden paths", () => {
  const directories = blueprintDirectories();
  const kinds = scaffoldKinds();

  it("lists exactly the directories under blueprints/, each under its own name", () => {
    expect(manifest.schema).toBe("agenticai.golden-paths/1.0");
    expect(directories).toEqual([
      "agenticai-chatbot-agent",
      "agenticai-crewai-agent",
      "agenticai-langgraph-agent",
      "agenticai-multi-agent",
      "agenticai-task-agent",
    ]);
    expect(catalogProblems(manifest, directories, kinds)).toEqual([]);
    expect(manifest.paths.map((item) => item.name).sort()).toEqual(directories);
    for (const item of manifest.paths) {
      expect(item.directory).toBe(`blueprints/${item.name}`);
      // What makes a directory a golden path: its Bedrock configuration and its code.
      expect(fs.statSync(path.join(BLUEPRINT, item.directory)).isDirectory()).toBe(true);
      expect(fs.existsSync(path.join(BLUEPRINT, item.directory, "bedrock.config.yaml"))).toBe(true);
    }
    // The manifest is the only file beside the golden paths: nothing else in the directory is a catalog.
    const files = fs.readdirSync(BLUEPRINTS, { withFileTypes: true }).filter((entry) => !entry.isDirectory()).map((entry) => entry.name);
    expect(files).toEqual(["golden-paths.json"]);
  });

  it("is refused by the same check when a golden path is missing, unknown, doubled or filed elsewhere", () => {
    // A golden path that was added to the repository and not to the manifest.
    expect(catalogProblems(manifest, [...directories, "agenticai-voice-agent"], kinds)).toEqual([
      "blueprints/agenticai-voice-agent is not in the manifest",
    ]);
    // One that the manifest still lists after its directory was removed.
    expect(catalogProblems(manifest, directories.filter((name) => name !== "agenticai-crewai-agent"), kinds)).toEqual([
      "agenticai-crewai-agent has no directory under blueprints/",
    ]);
    const doubled = copyOf(manifest);
    doubled.paths.push({ ...doubled.paths[0] });
    expect(catalogProblems(doubled, directories, kinds)).toContain("agenticai-task-agent is listed twice");
    const moved = copyOf(manifest);
    moved.paths[0].directory = "examples/agenticai-task-agent";
    expect(catalogProblems(moved, directories, kinds)).toEqual([
      "agenticai-task-agent names the directory examples/agenticai-task-agent",
    ]);
    const renamed = copyOf(manifest);
    renamed.paths[1].name = "chatbot";
    expect(catalogProblems(renamed, directories, kinds)).toEqual([
      "blueprints/agenticai-chatbot-agent is not in the manifest",
      "chatbot has no directory under blueprints/",
      "chatbot names the directory blueprints/agenticai-chatbot-agent",
    ]);
  });

  it("gives every golden path a kind the developer CLI scaffolds, and no kind twice", () => {
    expect(kinds).toEqual(["task", "chatbot", "langgraph", "crewai", "multi-agent"]);
    expect(manifest.paths.map((item) => item.kind).sort()).toEqual([...kinds].sort());
    for (const item of manifest.paths) {
      // The kind is in the name of the directory: `agenticai init --kind task` scaffolds a task agent.
      expect(item.name).toBe(item.kind.endsWith("agent") ? `agenticai-${item.kind}` : `agenticai-${item.kind}-agent`);
    }
    // Twins: a kind the CLI does not know, and a kind used twice.
    const unknown = copyOf(manifest);
    unknown.paths[0].kind = "voice";
    expect(catalogProblems(unknown, directories, kinds)).toEqual([
      "agenticai-task-agent has the kind voice, which the developer CLI does not scaffold",
    ]);
    const twice = copyOf(manifest);
    twice.paths[1].kind = "task";
    expect(catalogProblems(twice, directories, kinds)).toEqual([
      "agenticai-chatbot-agent has the kind task, which another golden path has",
    ]);
  });

  it("names the golden paths as README section 7 does: the same five, in its order, with its framework and best fit", () => {
    const table = readmeGoldenPaths();
    expect(table).toHaveLength(5);
    expect(manifest.paths.map((item) => item.name)).toEqual(table.map((row) => row.name));
    for (const [index, item] of manifest.paths.entries()) {
      expect(item.bestFit).toBe(table[index].bestFit);
      // The README writes a framework as a name (Strands), the manifest as the word a registration carries (strands).
      expect(item.framework).toBe(table[index].framework.toLowerCase());
      // The title is the directory's name as a person says it.
      expect(`agenticai-${item.title.toLowerCase().replace(/ /g, "-")}`).toBe(item.name);
    }
    // Where a golden path names its framework itself, the manifest says the same.
    for (const item of manifest.paths) {
      const own = /^framework:\s*(\S+)\s*$/m.exec(fs.readFileSync(path.join(BLUEPRINT, item.directory, "bedrock.config.yaml"), "utf8"));
      if (own) expect(item.framework).toBe(own[1]);
    }
    expect(manifest.paths.filter((item) => item.framework !== "strands").map((item) => item.framework)).toEqual(["langgraph", "crewai"]);
  });

  it("publishes version 1.0.0 of each, released on a day of the calendar, with no end of support", () => {
    const today = new Date().toISOString().slice(0, 10);
    for (const item of manifest.paths) {
      expect(item.versions.map((version) => version.version)).toEqual(["1.0.0"]);
      for (const version of item.versions) {
        expect(isCalendarDay(version.released)).toBe(true);
        // A version cannot have been released after the day this runs.
        expect(version.released <= today).toBe(true);
        // No end of support is published. The date is the owner's to set, never the repository's to
        // invent: when the owner publishes one, this is the expectation to change, in that commit.
        expect(version.supportedUntil).toBeNull();
        expect(version.deprecated).toBe(false);
        expect(version.notes).toBe("");
      }
    }
    // Twins for the date check itself.
    for (const day of ["2026-11-29", "2024-02-29", "1999-12-31"]) expect(isCalendarDay(day)).toBe(true);
    for (const day of ["2026-02-30", "2025-02-29", "2026-13-01", "2026-00-10", "26-11-29", "2026-11-29T00:00:00Z", "", "<date of the commit>"]) {
      expect(isCalendarDay(day)).toBe(false);
    }
  });
});

describe("Phase 32 — the manifest is one the portal API serves", () => {
  const whereApiHas = (file: string): typeof it => (fs.existsSync(file) ? it : it.skip);

  whereApiHas(SCHEMA)("is valid against the schema the portal API publishes for it", () => {
    const schema = JSON.parse(fs.readFileSync(SCHEMA, "utf8")) as Json;
    expect(schema.$id).toBe(manifest.schema);
    expect(schemaProblems(schema, manifest)).toEqual([]);
    // The check is not an empty one: each of these breaks the contract in one place.
    const broken = (change: (candidate: Manifest) => void): string[] => {
      const candidate = copyOf(manifest);
      change(candidate);
      return schemaProblems(schema, candidate);
    };
    expect(broken((m) => void (m.schema = "agenticai.golden-paths/2.0"))).toEqual(['$.schema: is not "agenticai.golden-paths/1.0"']);
    expect(broken((m) => void ((m.paths[0] as unknown as Json).owner = "platform"))).toEqual([
      "$.paths[0]: has owner, which the schema does not allow",
    ]);
    expect(broken((m) => void (m.paths[2].kind = "voice"))).toEqual([
      "$.paths[2].kind: is not one of task, chatbot, langgraph, crewai, multi-agent",
    ]);
    expect(broken((m) => void (m.paths[0].versions[0].released = "29 November 2026"))[0]).toMatch(/^\$\.paths\[0\]\.versions\[0\]\.released: does not match /);
    expect(broken((m) => void (m.paths[0].versions = []))).toEqual(["$.paths[0].versions: has fewer than 1 items"]);
    expect(broken((m) => void delete (m.paths[4] as unknown as Json).directory)).toEqual(["$.paths[4]: has no directory"]);
    expect(broken((m) => void (m.paths[0].directory = "/blueprints/agenticai-task-agent"))[0]).toMatch(/^\$\.paths\[0\]\.directory: does not match /);
    expect(broken((m) => void ((m.paths[0].versions[0] as unknown as Json).deprecated = "no"))).toEqual([
      "$.paths[0].versions[0].deprecated: is string, not boolean",
    ]);
    // A date is allowed where none is published, and so is leaving the field out.
    expect(broken((m) => void (m.paths[0].versions[0].supportedUntil = "2027-12-31"))).toEqual([]);
    expect(broken((m) => void delete m.paths[0].versions[0].supportedUntil)).toEqual([]);
    // A keyword the check does not know is reported, never skipped.
    expect(schemaProblems({ type: "object", minProperties: 1 }, {})).toEqual(["$: the schema uses 'minProperties', which this check does not know"]);
  });

  whereApiHas(READER)("is accepted by the portal API's own reader, which refuses what the schema cannot say", () => {
    // The reader needs the standard library only. No bytecode is written beside its source.
    const read = (file: string): { status: number | null; stdout: string; stderr: string } =>
      spawnSync(
        "python3",
        [
          "-c",
          "import sys\nsys.dont_write_bytecode = True\nsys.path.insert(0, sys.argv[1])\nfrom portal_api import golden_paths\n" +
            "catalog = golden_paths.load_file(sys.argv[2])\nprint(','.join(item.name for item in catalog.paths))",
          PORTAL_API,
          file,
        ],
        { encoding: "utf8" },
      );
    const accepted = read(MANIFEST);
    expect(accepted.stderr).toBe("");
    expect(accepted.status).toBe(0);
    expect(accepted.stdout.trim().split(",")).toEqual(manifest.paths.map((item) => item.name));
    // Twins: the same file with an end of support before the release, and with a day that does not exist.
    const refused = (name: string, change: (candidate: Manifest) => void): string => {
      const candidate = copyOf(manifest);
      change(candidate);
      const file = path.join(scratch, name);
      fs.writeFileSync(file, JSON.stringify(candidate));
      const result = read(file);
      expect(result.status).not.toBe(0);
      return result.stderr;
    };
    expect(refused("ended-before-release.json", (m) => void (m.paths[0].versions[0].supportedUntil = "2020-01-01"))).toContain(
      "the golden-path catalog is invalid",
    );
    expect(refused("no-such-day.json", (m) => void (m.paths[0].versions[0].released = "2026-02-30"))).toContain(
      "the golden-path catalog is invalid",
    );
  });

  whereApiHas(path.join(PORTAL_API, "build.sh"))("is the file the portal API's build puts in its package by default", () => {
    const build = fs.readFileSync(path.join(PORTAL_API, "build.sh"), "utf8");
    const fallback = /^GOLDEN_PATHS_FILE="\$\{GOLDEN_PATHS_FILE:-([^}]+)\}"$/m.exec(build);
    expect(fallback).not.toBeNull();
    // The build runs in the API's directory, so the path is relative to it.
    expect(path.resolve(PORTAL_API, fallback![1])).toBe(MANIFEST);
    expect(build).toContain('cp "$GOLDEN_PATHS_FILE" dist/catalog/golden-paths.json');
  });
});

const PLATFORM = "222222222222";
const CELL = "444444444444";
const REGION = "eu-west-1";
const WEB_ACL = `arn:aws:wafv2:us-east-1:${PLATFORM}:global/webacl/portal/11111111-2222-4333-8444-555555555555`;
const EXTERNAL_ID = "portal-fleet-reader-0123456789";
const TENANT_MAP = { "product-teams": ["ws1", "ws2"] };
const apiCode = path.join(scratch, "api");
const webDist = path.join(scratch, "web");
fs.mkdirSync(apiCode);
fs.mkdirSync(webDist);
for (const name of ["handler.py", "authorizer_handler.py"]) {
  fs.writeFileSync(path.join(apiCode, name), "def handler(event, context):\n    return {}\n");
}
fs.writeFileSync(path.join(webDist, "index.html"), "<!doctype html><title>portal</title>\n");

const cell = (overrides: Partial<PortalCell> = {}): PortalCell => ({
  tenantId: "ws1",
  agentId: "travel-agent",
  environment: "nonprod",
  accountId: CELL,
  region: REGION,
  externalId: EXTERNAL_ID,
  ...overrides,
});

function portalStack(cells: PortalCell[], overrides: Partial<AgentFactoryPortalStackProps> = {}): AgentFactoryPortalStack {
  return new AgentFactoryPortalStack(new App(), "Portal", {
    env: { account: PLATFORM, region: REGION },
    environment: "nonprod",
    identityProvider: "cognito",
    webAclArn: WEB_ACL,
    cells,
    apiCodePath: apiCode,
    webDistPath: webDist,
    groupTenantMap: TENANT_MAP,
    // A deployment always says which generation of the origin secret it means; this is a first one.
    originSecretGeneration: 1,
    ...overrides,
  });
}

describe("Phase 32 — \"my agents\" reads the newest pipeline execution with the reads the role already holds", () => {
  const portal = (cells: PortalCell[]): Template => Template.fromStack(portalStack(cells));
  type Statement = { Sid?: string; Action: string | string[]; Resource: unknown };
  const statements = (template: Template): Statement[] =>
    Object.values(template.findResources("AWS::IAM::ManagedPolicy")).flatMap(
      (policy) => (policy as { Properties: { PolicyDocument: { Statement: Statement[] } } }).Properties.PolicyDocument.Statement,
    );
  const pipelineStatements = (template: Template): Statement[] =>
    statements(template).filter((statement) => [statement.Action].flat().some((action) => action.startsWith("codepipeline:")));

  it("holds two CodePipeline reads on exactly the pipelines the cells name", () => {
    const template = portal([
      cell({ pipelineName: "agenticai-workload-ws1-travel-agent" }),
      cell({ tenantId: "ws2", agentId: "claims-agent", pipelineName: "agenticai-workload-ws2-claims-agent" }),
      cell({ agentId: "second-agent", pipelineName: "agenticai-workload-ws1-travel-agent" }),
    ]);
    const found = pipelineStatements(template);
    expect(found).toHaveLength(1);
    expect(found[0].Sid).toBe("PortalReadReleaseEvidence");
    expect([found[0].Action].flat().sort()).toEqual(["codepipeline:ListActionExecutions", "codepipeline:ListPipelineExecutions"]);
    expect([...PORTAL_API_PIPELINE_ACTIONS].sort()).toEqual(["codepipeline:ListActionExecutions", "codepipeline:ListPipelineExecutions"]);
    // Each named pipeline once, in the portal's own account and Region, and no pattern.
    const resources = JSON.stringify(found[0].Resource);
    for (const name of ["agenticai-workload-ws1-travel-agent", "agenticai-workload-ws2-claims-agent"]) {
      expect(resources.split(`:codepipeline:${REGION}:${PLATFORM}:${name}"`)).toHaveLength(2);
    }
    expect(resources).not.toContain("*");
    // It reads executions. It cannot start, stop or approve one, or read the pipeline's definition.
    const all = statements(template).flatMap((statement) => [statement.Action].flat());
    for (const action of [
      "codepipeline:StartPipelineExecution",
      "codepipeline:StopPipelineExecution",
      "codepipeline:PutApprovalResult",
      "codepipeline:RetryStageExecution",
      "codepipeline:GetPipeline",
      "codepipeline:GetPipelineState",
    ]) {
      expect(all).not.toContain(action);
    }
  });

  it("holds no CodePipeline action when no cell names a pipeline: the page then says that none is configured", () => {
    expect(pipelineStatements(portal([cell(), cell({ tenantId: "ws2", agentId: "claims-agent" })]))).toEqual([]);
    // Twin: one cell with a pipeline is enough for the statement, and it names that pipeline alone.
    const one = pipelineStatements(portal([cell(), cell({ tenantId: "ws2", agentId: "claims-agent", pipelineName: "agenticai-workload-ws2" })]));
    expect(one).toHaveLength(1);
    expect(JSON.stringify(one[0].Resource)).toContain(`:codepipeline:${REGION}:${PLATFORM}:agenticai-workload-ws2"`);
  });

  const pipelines = path.join(PORTAL_API, "portal_api", "aws", "pipelines.py");
  (fs.existsSync(pipelines) ? it : it.skip)("is asked for those two operations by the read API's pipeline reads, and for no other", () => {
    const source = fs.readFileSync(pipelines, "utf8");
    const called = new Set<string>();
    for (const match of source.matchAll(/\bclient\.([a-z][a-z0-9_]*)\(/g)) called.add(match[1]);
    for (const match of source.matchAll(/\bget_paginator\(\s*"([a-z][a-z0-9_]*)"\s*\)/g)) called.add(match[1]);
    called.delete("get_paginator");
    expect([...called].sort()).toEqual(["list_action_executions", "list_pipeline_executions"]);
    // "My agents" asks for the newest execution through the same module as the release evidence.
    expect(source).toContain("def latest_execution(");
    expect(source).toContain("def recent_executions(");
  });
});

describe("Phase 32 — the repository that receives onboarding descriptors", () => {
  const REPOSITORY = {
    provider: "github",
    webUrl: "https://github.example.com/example-org/agent-onboarding",
    branch: "main",
    pathTemplate: "onboarding/{tenantId}/{agentId}.json",
  };
  const refusedWith = (block: unknown): string => {
    try {
      resolvePortalOnboardingRepository(block);
    } catch (error) {
      return (error as Error).message;
    }
    return "";
  };
  type Synthesized = { Type: string; Properties: Record<string, unknown> };
  const resourcesOf = (stack: Stack): Record<string, Synthesized> =>
    (Template.fromStack(stack).toJSON() as { Resources: Record<string, Synthesized> }).Resources;
  const CONTEXT = {
    "agenticai/portalEnvironment": "nonprod",
    "agenticai/portalAccountId": PLATFORM,
    "agenticai/portalWebAclArn": WEB_ACL,
    "agenticai/portalOriginSecretGeneration": 1,
    "agenticai/portalApiCodePath": apiCode,
    "agenticai/portalWebDistPath": webDist,
    "agenticai/portalGroupTenantMap": JSON.stringify(TENANT_MAP),
    "agenticai/portalCells": JSON.stringify([
      { tenantId: "ws1", agentId: "travel-agent", accountId: CELL, region: REGION, externalId: EXTERNAL_ID },
    ]),
  };
  const fromContext = (extra: Record<string, unknown> = {}): AgentFactoryPortalStack => {
    const app = new App({ context: { ...CONTEXT, ...extra } });
    expect(addAgentFactoryPortalStage(app, "agent-factory-portal", REGION)).toBe(true);
    return app.node.findChild(portalStackName("nonprod")) as AgentFactoryPortalStack;
  };
  const KEY = "agenticai/portalOnboardingRepository";

  it("is not in config.json unless the deployment names one: the page then offers the download only", () => {
    const stack = portalStack([cell()]);
    expect("onboardingRepository" in stack.webConfig).toBe(false);
    expect("onboardingRepository" in fromContext().webConfig).toBe(false);
    // Twin: a named repository is written with its four values, defaults filled in.
    expect(portalStack([cell()], { onboardingRepository: { ...REPOSITORY, provider: "github" } }).webConfig.onboardingRepository).toEqual(REPOSITORY);
    expect(fromContext({ [KEY]: JSON.stringify({ provider: "github", webUrl: REPOSITORY.webUrl }) }).webConfig.onboardingRepository).toEqual(
      REPOSITORY,
    );
    // The context value is JSON on the command line and an object in cdk.json.
    expect(fromContext({ [KEY]: { provider: "github", webUrl: `${REPOSITORY.webUrl}/` } }).webConfig.onboardingRepository).toEqual(REPOSITORY);
    // The rest of config.json is what it was: the same keys, and the same values where they are not references.
    const named = fromContext({ [KEY]: JSON.stringify(REPOSITORY) }).webConfig;
    const plain = fromContext().webConfig;
    expect(Object.keys(named).sort()).toEqual([...Object.keys(plain), "onboardingRepository"].sort());
    for (const key of ["apiBaseUrl", "environment", "features", "authProvider"]) expect(named[key]).toEqual(plain[key]);
  });

  it("changes the published configuration and nothing else: no role, permission, secret, route or function", () => {
    const without = resourcesOf(fromContext());
    const named = resourcesOf(fromContext({ [KEY]: JSON.stringify(REPOSITORY) }));
    expect(Object.keys(named).sort()).toEqual(Object.keys(without).sort());
    const differing = Object.keys(named).filter((id) => JSON.stringify(named[id]) !== JSON.stringify(without[id]));
    // The one resource that publishes the web bundle and config.json.
    expect(differing.map((id) => named[id].Type)).toEqual(["Custom::CDKBucketDeployment"]);
    // The portal holds no credential for the repository: nothing of the stack names its host.
    const template = JSON.stringify(named);
    expect(template).not.toContain("github.example.com");
    expect(Object.values(named).filter((resource) => resource.Type === "AWS::SecretsManager::Secret")).toHaveLength(
      Object.values(without).filter((resource) => resource.Type === "AWS::SecretsManager::Secret").length,
    );
  });

  it("fills in the branch and the path, drops a trailing slash, and keeps what a deployment chose", () => {
    expect(resolvePortalOnboardingRepository({ provider: "github", webUrl: REPOSITORY.webUrl })).toEqual(REPOSITORY);
    expect(resolvePortalOnboardingRepository({ provider: "github", webUrl: `${REPOSITORY.webUrl}//` })).toEqual(REPOSITORY);
    expect(resolvePortalOnboardingRepository({ ...REPOSITORY, branch: null, pathTemplate: null })).toEqual(REPOSITORY);
    expect(
      resolvePortalOnboardingRepository({ ...REPOSITORY, branch: " intake/2026-q4 ", pathTemplate: "requests/{agentId}.onboarding.json" }),
    ).toEqual({ ...REPOSITORY, branch: "intake/2026-q4", pathTemplate: "requests/{agentId}.onboarding.json" });
    expect(resolvePortalOnboardingRepository({ ...REPOSITORY, webUrl: "https://git.example.com:8443/team.one/agent_onboarding" }).webUrl).toBe(
      "https://git.example.com:8443/team.one/agent_onboarding",
    );
    // A checked block is checked again unchanged: the stack applies the rule to every caller.
    expect(resolvePortalOnboardingRepository(resolvePortalOnboardingRepository(REPOSITORY))).toEqual(REPOSITORY);
    expect([PORTAL_ONBOARDING_BRANCH_DEFAULT, PORTAL_ONBOARDING_PATH_TEMPLATE_DEFAULT]).toEqual(["main", "onboarding/{tenantId}/{agentId}.json"]);
  });

  it("refuses an address that is not the https page of one repository", () => {
    const address = "webUrl must be an https URL without credentials, query or fragment.";
    for (const webUrl of [
      "http://github.example.com/example-org/agent-onboarding",
      "javascript:alert(1)",
      "github.example.com/example-org/agent-onboarding",
      "https://user:secret@github.example.com/example-org/agent-onboarding",
      "https://github.example.com/example-org/agent-onboarding?tab=readme",
      "https://github.example.com/example-org/agent-onboarding#readme",
      "http://localhost:3000/example-org/agent-onboarding",
    ]) {
      expect(refusedWith({ ...REPOSITORY, webUrl })).toBe(`Portal onboarding repository: ${address}`);
    }
    const page = "webUrl must be the address of the repository page, as https://<host>/<owner>/<repository>.";
    for (const webUrl of [
      "https://github.example.com",
      "https://github.example.com/example-org",
      "https://github.example.com/example-org/agent-onboarding/tree/main",
      "https://github.example.com/example-org/agent-onboarding.git",
      // An address is read as a browser reads it: a dot segment is not an owner or a repository.
      "https://github.example.com/example-org/..",
      "https://github.example.com/./agent-onboarding",
      // Stricter than the web application: the address holds a host, an owner and a repository, and no other character.
      "https://github.example.com/example-org/agent onboarding",
      "https://github.example.com/example-org/agent-onboarding?",
      "https://github.example.com/example org/agent-onboarding",
    ]) {
      expect(refusedWith({ ...REPOSITORY, webUrl })).toBe(`Portal onboarding repository: ${page}`);
    }
    for (const webUrl of ["https://<host>/<owner>/<repository>", undefined, "", "   ", 7, null]) {
      expect(refusedWith({ ...REPOSITORY, webUrl })).toBe("Portal onboarding repository: webUrl is missing or still a placeholder.");
    }
  });

  it("refuses another provider, a branch or a path that could leave its place in the address, and a key it does not know", () => {
    for (const provider of ["gitlab", "GitHub", undefined, null, ""]) {
      expect(refusedWith({ ...REPOSITORY, provider })).toBe('Portal onboarding repository: provider must be "github".');
    }
    for (const branch of ["", "main?x=1", "a b", "../main", "a/../b", "a//b", "main/", "-main", 7, "a".repeat(101)]) {
      expect(refusedWith({ ...REPOSITORY, branch })).toBe(
        'Portal onboarding repository: branch must be a branch name of letters, digits, ".", "_", "-" and "/".',
      );
    }
    for (const branch of ["main", "release/1.0", "intake_2026", "a".repeat(100)]) {
      expect(refusedWith({ ...REPOSITORY, branch })).toBe("");
    }
    for (const pathTemplate of [
      "",
      "onboarding/{agent}.json",
      "/onboarding/{agentId}.json",
      "onboarding/../{agentId}.json",
      "onboarding/./{agentId}.json",
      "onboarding/{tenantId}.json",
      "onboarding/{agentId}?x.json",
      "onboarding/{agentId",
      "onboarding/<tenantId>/<agentId>.json",
      "onboarding//{agentId}.json",
      "onboarding/{agentId}/{workstreamId}.json",
      9,
    ]) {
      expect(refusedWith({ ...REPOSITORY, pathTemplate })).toMatch(/^Portal onboarding repository: pathTemplate must be a relative path that contains \{agentId\}/);
    }
    for (const pathTemplate of ["{agentId}.json", "requests/{agentId}.onboarding.json", "a/b/{tenantId}/{agentId}/descriptor.json"]) {
      expect(refusedWith({ ...REPOSITORY, pathTemplate })).toBe("");
    }
    // A misspelt key would fall back to the default without a word.
    expect(refusedWith({ ...REPOSITORY, baseBranch: "release" })).toBe(
      "Portal onboarding repository: 'baseBranch' is not one of its keys (provider, webUrl, branch, pathTemplate).",
    );
    // Every problem of a block is named, and a block that is not an object is refused whole.
    const all = refusedWith({ provider: "bitbucket", webUrl: "", branch: "..", pathTemplate: "x" });
    for (const part of ["provider must be", "webUrl is missing", "branch must be", "pathTemplate must be"]) expect(all).toContain(part);
    for (const block of [[], "https://github.example.com/example-org/agent-onboarding", 5, null, true]) {
      expect(refusedWith(block)).toMatch(/^Portal onboarding repository: it must be an object/);
    }
  });

  it("stops synthesis on such a block, on the stage and in the stack, and names the context key", () => {
    const broken = { ...REPOSITORY, webUrl: "http://github.example.com/example-org/agent-onboarding" };
    expect(() => fromContext({ [KEY]: JSON.stringify(broken) })).toThrow(
      "Context agenticai/portalOnboardingRepository: Portal onboarding repository: webUrl must be an https URL",
    );
    expect(() => fromContext({ [KEY]: "not json" })).toThrow("Context agenticai/portalOnboardingRepository must be valid JSON.");
    expect(() => fromContext({ [KEY]: '"https://github.example.com/example-org/agent-onboarding"' })).toThrow(/it must be an object/);
    expect(() => portalStack([cell()], { onboardingRepository: broken as never })).toThrow(/webUrl must be an https URL/);
    // Twin: the same block with the address corrected.
    expect(() => fromContext({ [KEY]: JSON.stringify(REPOSITORY) })).not.toThrow();
    expect(() => portalStack([cell()], { onboardingRepository: REPOSITORY as never })).not.toThrow();
  });

  const webConfig = path.join(BLUEPRINT, "apps", "agent-factory-portal", "web", "src", "config", "runtimeConfig.ts");
  (fs.existsSync(webConfig) ? it : it.skip)("keeps the synthesis rules for the branch and the path the same as the web application's", () => {
    // The web application's parser is the authority for what it will use (parseOnboardingRepository).
    const source = fs.readFileSync(webConfig, "utf8");
    expect(/^const BRANCH = \/(.+)\/;$/m.exec(source)![1]).toBe(PORTAL_ONBOARDING_BRANCH_PATTERN.source);
    expect(/^const PATH_TEMPLATE = \/(.+)\/;$/m.exec(source)![1]).toBe(PORTAL_ONBOARDING_PATH_TEMPLATE_PATTERN.source);
    expect(/^export const DEFAULT_ONBOARDING_BRANCH = '([^']+)';$/m.exec(source)![1]).toBe(PORTAL_ONBOARDING_BRANCH_DEFAULT);
    expect(/^export const DEFAULT_ONBOARDING_PATH_TEMPLATE = '([^']+)';$/m.exec(source)![1]).toBe(PORTAL_ONBOARDING_PATH_TEMPLATE_DEFAULT);
    // The checks that are not a pattern are written the same way there.
    for (const line of [
      "if (raw.provider !== 'github')",
      "url.protocol !== 'https:' || url.username || url.password || url.search || url.hash",
      "url.pathname.split('/').filter(Boolean).length !== 2 || url.pathname.endsWith('.git')",
      "!value.includes('..') && !value.includes('//') && !value.endsWith('/')",
      "names.every((n) => n === 'tenantId' || n === 'agentId')",
      "names.includes('agentId')",
    ]) {
      expect(source).toContain(line);
    }
  });
});
