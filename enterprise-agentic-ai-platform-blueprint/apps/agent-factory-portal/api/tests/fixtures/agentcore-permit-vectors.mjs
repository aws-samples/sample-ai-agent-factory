// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
//
// Writes, to standard output, the policy statements the blueprint's own compiler emits
// (composeAgentCorePolicyDefinitions in packages/platform-tool-catalogue/src/tool-catalogue.ts)
// for a fixed set of inputs, each with the permits it stands for. The permits are worked out
// here from the inputs, not from the statements, so that the Python port of the grammar
// (portal_api/mappers/tool_access.py::parse_permit) is checked against something it did not
// produce itself.
//
// The result is kept as agentcore-permit-vectors.json beside this file. To write it again after
// the compiler changed, from the API directory (Node.js 22.6 or later, which reads TypeScript
// by removing its types):
//
//   node --experimental-strip-types tests/fixtures/agentcore-permit-vectors.mjs \
//     ../../../packages/platform-tool-catalogue/src/tool-catalogue.ts \
//     > tests/fixtures/agentcore-permit-vectors.json
//
// tests/test_tool_access.py runs this script when such a Node.js is installed and fails when
// its output is not the file.
import { pathToFileURL } from "node:url";

const source = process.argv[2];
if (!source) {
  process.stderr.write("usage: agentcore-permit-vectors.mjs <path to tool-catalogue.ts>\n");
  process.exit(2);
}
const { composeAgentCorePolicyDefinitions, PLATFORM_TOOL_CATALOGUE } = await import(pathToFileURL(source).href);

const gatewayArn = "arn:aws:bedrock-agentcore:eu-west-1:444444444444:gateway/ws1-tools-abcdefghij";
const targetNames = { "tool-echo": "target-tool-echo", "tool-ping": "target-tool-ping" };
const echo = PLATFORM_TOOL_CATALOGUE["tool-echo"];
const ping = PLATFORM_TOOL_CATALOGUE["tool-ping"];

// A role session's ARN: the role's ARN with the service and the resource type replaced.
const assumed = (roleArn) => roleArn.replace(":iam::", ":sts::").replace(":role/", ":assumed-role/");

const vectors = [];
function add(name, tools, authorizerType, iamRoleArns) {
  const options = { authorizerType, gatewayArn, targetNames, policyNamePrefix: "AgenticAI_nonprod_ws1_travel_pe" };
  if (iamRoleArns) options.iamRoleArns = iamRoleArns;
  const byId = Object.fromEntries(tools.map((tool) => [tool.toolId, tool]));
  for (const definition of composeAgentCorePolicyDefinitions(tools, options)) {
    const action = `${targetNames[definition.toolId]}___${definition.toolId}`;
    const permits =
      authorizerType === "AWS_IAM"
        ? [...iamRoleArns].sort().map((roleArn) => ({ kind: "iam_role", principal: assumed(roleArn), action, gatewayArn, groups: [] }))
        : [{ kind: "oauth_user", principal: null, action, gatewayArn, groups: [...(byId[definition.toolId].allowedGroups ?? [])] }];
    vectors.push({
      name: `${name}: ${definition.toolId}`,
      authorizerType,
      toolId: definition.toolId,
      policyName: definition.policyName,
      statement: definition.statement,
      permits,
    });
  }
}

add("AWS IAM, one role", [echo], "AWS_IAM", ["arn:aws:iam::444444444444:role/AgenticAI-Runtime-ws1-travel"]);
add("AWS IAM, two roles and two tools", [ping, echo], "AWS_IAM", [
  "arn:aws:iam::444444444444:role/role.b+c=d,e@f_g-h",
  "arn:aws:iam::444444444444:role/AgenticAI-Runtime-ws1-travel",
]);
add("AWS IAM, a role of another partition and account", [echo], "AWS_IAM", ["arn:aws-us-gov:iam::555555555555:role/GovRuntime"]);
add("JWT, every authenticated user", [echo, ping], "CUSTOM_JWT");
add("JWT, one group", [{ ...echo, allowedGroups: ["retail-developers"] }], "CUSTOM_JWT");
add("JWT, three groups", [{ ...echo, allowedGroups: ["retail-developers", "finance.eu", "a+b=c,d@e_f"] }], "CUSTOM_JWT");

process.stdout.write(`${JSON.stringify({ source: "packages/platform-tool-catalogue/src/tool-catalogue.ts", gatewayArn, vectors }, null, 2)}\n`);
