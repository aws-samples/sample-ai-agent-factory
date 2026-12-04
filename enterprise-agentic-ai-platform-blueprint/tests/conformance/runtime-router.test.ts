import { App, Aspects, PermissionsBoundary, Tags } from "aws-cdk-lib";
import { Match, Template } from "aws-cdk-lib/assertions";
import { AwsSolutionsChecks, NIST80053R5Checks } from "cdk-nag";
import { RuntimeRouterStack, RuntimeRouterStackProps } from "../../pipelines/runtime-router-stack";

const props: RuntimeRouterStackProps = {
  env: { account: "111111111111", region: "eu-west-1" },
  runtimeId: "reviewed_runtime-abcdefghij", runtimeVersion: "2",
  sourceRevision: `s3-sha256:${"a".repeat(64)}`, functionName: "reviewed-runtime-router",
  routingRoleName: "ReviewedRuntimeRouting",
  healthAlarmName: "agenticai-runtime-canary-nonprod-shared-shared",
  pipelineCanaryRoleArn: "arn:aws:iam::111111111111:role/AgenticAI-WLP-shared-shared-Canary",
  baselineLambdaVersion: "1", baselineRuntimeVersion: "1",
  runtimeContainerDigestUri: `111111111111.dkr.ecr.eu-west-1.amazonaws.com/reviewed@sha256:${"b".repeat(64)}`,
};

test("router pins retained endpoints and publishes an immutable candidate while alias stays at baseline", () => {
  const app = new App();
  const stack = new RuntimeRouterStack(app, "Router", props);
  Aspects.of(app).add(new AwsSolutionsChecks({ verbose: true }));
  Aspects.of(app).add(new NIST80053R5Checks({ verbose: true }));
  const template = Template.fromStack(stack);
  template.hasResource("AWS::BedrockAgentCore::RuntimeEndpoint", {
    Properties: { AgentRuntimeId: props.runtimeId, AgentRuntimeVersion: "2", Name: "pinned_v2" },
    DeletionPolicy: "Retain", UpdateReplacePolicy: "Retain",
  });
  template.hasResourceProperties("AWS::Lambda::Alias", {
    Name: "live", FunctionVersion: "1",
  });
  template.hasResourceProperties("AWS::Lambda::Function", {
    Environment: { Variables: Match.objectLike({
      AGENTCORE_ENDPOINT: "pinned_v2", AGENTCORE_VERSION: "2", SOURCE_REVISION: props.sourceRevision,
    }) },
  });
  template.resourceCountIs("AWS::Lambda::Version", 1);
  template.resourceCountIs("AWS::CloudWatch::Alarm", 3);
  template.hasResourceProperties("AWS::CloudWatch::CompositeAlarm", {
    AlarmName: props.healthAlarmName,
  });
  template.hasResourceProperties("AWS::CloudWatch::Alarm", {
    AlarmName: `${props.healthAlarmName}-first-token`, Threshold: 1500,
    TreatMissingData: "breaching", ExtendedStatistic: "p99",
  });
  template.hasResourceProperties("AWS::IAM::Role", {
    RoleName: props.routingRoleName,
    AssumeRolePolicyDocument: Match.objectLike({ Statement: Match.arrayWith([
      Match.objectLike({ Principal: { AWS: props.pipelineCanaryRoleArn } }),
    ]) }),
  });
  const assembly = app.synth();
  expect(assembly.getStackArtifact(stack.artifactId).messages.filter(m => m.level === "error")).toEqual([]);
});

test.each([
  { label: "L0", baselineLambdaVersion: undefined, baselineRuntimeVersion: undefined },
  { label: "published baseline", baselineLambdaVersion: "1", baselineRuntimeVersion: "1" },
])("router passes regulated checks with encrypted logs and exact execution-role grants ($label)", baseline => {
  const boundaryArn = "arn:aws:iam::111111111111:policy/ReviewedRouterBoundary";
  const app = new App();
  const stack = new RuntimeRouterStack(app, "RouterLogs", {
    ...props, baselineLambdaVersion: baseline.baselineLambdaVersion,
    baselineRuntimeVersion: baseline.baselineRuntimeVersion,
    permissionsBoundary: PermissionsBoundary.fromArn(boundaryArn),
  });
  Aspects.of(app).add(new AwsSolutionsChecks({ verbose: true }));
  Aspects.of(app).add(new NIST80053R5Checks({ verbose: true }));
  const template = Template.fromStack(stack);
  template.hasResourceProperties("AWS::Lambda::Function", {
    FunctionName: props.functionName, ReservedConcurrentExecutions: 10,
  });
  template.resourceCountIs("AWS::KMS::Key", 1);
  const keys = template.findResources("AWS::KMS::Key", {
    Properties: { EnableKeyRotation: true, PendingWindowInDays: 7 },
  });
  expect(Object.keys(keys)).toHaveLength(1);
  const [logKeyId] = Object.keys(keys);
  const roles = template.findResources("AWS::IAM::Role");
  template.resourceCountIs("AWS::IAM::Role", 2);
  for (const role of Object.values(roles)) {
    expect(role.Properties.PermissionsBoundary).toEqual(boundaryArn);
    expect(role.Properties.ManagedPolicyArns).toBeUndefined();
  }
  const executionRoles = Object.entries(roles).filter(([, role]) =>
    role.Properties.AssumeRolePolicyDocument.Statement.some(
      (statement: any) => statement.Principal?.Service === "lambda.amazonaws.com"));
  expect(executionRoles).toHaveLength(1);
  const [executionRoleId] = executionRoles[0]!;
  const groups = template.findResources("AWS::Logs::LogGroup", {
    Properties: { LogGroupName: `/aws/lambda/${props.functionName}` },
  });
  template.resourceCountIs("AWS::Logs::LogGroup", 1);
  expect(Object.keys(groups)).toHaveLength(1);
  const [logGroupId] = Object.keys(groups);
  expect(groups[logGroupId!]!.Properties.KmsKeyId).toEqual({
    "Fn::GetAtt": [logKeyId, "Arn"],
  });
  const policies = Object.values(template.findResources("AWS::IAM::Policy"));
  expect(policies).toHaveLength(1);
  expect(policies[0]!.Properties.Roles).toEqual([{ Ref: executionRoleId }]);
  expect(policies[0]!.Properties.PolicyDocument.Statement).toEqual([{
    Action: ["logs:CreateLogStream", "logs:PutLogEvents"], Effect: "Allow",
    Resource: { "Fn::GetAtt": [logGroupId, "Arn"] },
  }]);
  template.resourceCountIs("AWS::Logs::ResourcePolicy", 0);
  template.resourceCountIs("AWS::Lambda::Permission", 0);
  const assembly = app.synth();
  expect(assembly.getStackArtifact(stack.artifactId).messages.filter(m => m.level === "error")).toEqual([]);
});

test.each([
  { runtimeVersion: "0" }, { sourceRevision: "unreviewed" },
  { baselineLambdaVersion: undefined, baselineRuntimeVersion: "1" },
  { baselineLambdaVersion: "1", baselineRuntimeVersion: undefined },
])("invalid or partial baseline identities fail before synthesis: %p", override => {
  expect(() => new RuntimeRouterStack(new App(), "Invalid", { ...props, ...override })).toThrow();
});

test("successor publication preserves the whole CFN alias2, Endpoint14, old grants and native alarms", () => {
  // Runtime16 is a synthetic planning fixture, never a claimed future version.
  const synth = (runtimeVersion: string, retain14: boolean) => {
    const app = new App();
    const stack = new RuntimeRouterStack(app, "AgenticAI-RuntimeRouterStack", {
      ...props, runtimeVersion, baselineLambdaVersion: "2", baselineRuntimeVersion: "1",
      retainedManagedEndpointVersions: retain14 ? ["14"] : [],
      retainedInvokeRuntimeVersions: ["14"],
    });
    Tags.of(stack).add("deployment-scope", "fresh-security-remediation");
    return Template.fromStack(stack).toJSON();
  };
  const before = synth("14", false), after = synth("16", true);
  const resources = (template: any, type: string): Record<string, any> =>
    Object.fromEntries(Object.entries(template.Resources).filter(([, resource]: any) => resource.Type === type));
  const beforeAlias = resources(before, "AWS::Lambda::Alias");
  expect(resources(after, "AWS::Lambda::Alias")).toEqual(beforeAlias);
  expect(Object.values(beforeAlias)[0].Properties.FunctionVersion).toBe("2");
  expect(after.Resources.EndpointV14).toEqual(before.Resources.EndpointV14);
  expect(after.Resources.EndpointV14.DeletionPolicy).toBe("Retain");
  for (const type of ["AWS::CloudWatch::Alarm", "AWS::CloudWatch::CompositeAlarm"]) {
    expect(resources(after, type)).toEqual(resources(before, type));
  }
  const latency = Object.values(resources(after, "AWS::CloudWatch::Alarm"))
    .find((resource: any) => resource.Properties.ExtendedStatistic === "p99")!;
  expect(latency.Properties).toMatchObject({ Threshold: 1500, Period: 60, EvaluationPeriods: 1 });
  const execution = (template: any) => Object.values(resources(template, "AWS::IAM::Role"))
    .find((role: any) => role.Properties.AssumeRolePolicyDocument.Statement
      .some((statement: any) => statement.Principal?.Service === "lambda.amazonaws.com"))!;
  const oldGrants = execution(before).Properties.Policies[0].PolicyDocument.Statement[0].Resource;
  const newGrants = execution(after).Properties.Policies[0].PolicyDocument.Statement[0].Resource;
  const runtimeArn = (suffix = "") => ({ "Fn::Join": ["", ["arn:", { Ref: "AWS::Partition" },
    `:bedrock-agentcore:eu-west-1:111111111111:runtime/${props.runtimeId}${suffix}`]] });
  expect(oldGrants).toEqual([runtimeArn(), runtimeArn("/runtime-endpoint/pinned_v1"),
    runtimeArn("/runtime-endpoint/pinned_v14")]);
  expect(newGrants).toEqual([...oldGrants, runtimeArn("/runtime-endpoint/pinned_v16")]);
  const routing = Object.values(resources(after, "AWS::IAM::Role"))
    .find((role: any) => role.Properties.RoleName === props.routingRoleName)!;
  const statements = routing.Properties.Policies[0].PolicyDocument.Statement;
  expect(statements).toContainEqual({
    Action: "bedrock-agentcore:GetAgentRuntime", Effect: "Allow", Resource: runtimeArn(),
  });
  expect(JSON.stringify(statements)).not.toContain("cloudformation:");
});

test("routing role authorizes alias APIs on the unqualified owned function", () => {
  const stack = new RuntimeRouterStack(new App(), "RouterAliasPermissions", props);
  const template = Template.fromStack(stack);
  const functions = template.findResources("AWS::Lambda::Function", {
    Properties: { FunctionName: props.functionName },
  });
  expect(Object.keys(functions)).toHaveLength(1);
  const [functionId] = Object.keys(functions);
  const roles = template.findResources("AWS::IAM::Role", {
    Properties: { RoleName: props.routingRoleName },
  });
  expect(Object.values(roles)).toHaveLength(1);
  const policies = Object.values(roles)[0]!.Properties.Policies;
  const managed = policies.filter((policy: any) => policy.PolicyName === "ManageOwnedCanary");
  expect(managed).toHaveLength(1);
  const statements = managed[0]!.PolicyDocument.Statement;
  const aliasApis = statements.filter((statement: any) =>
    Array.isArray(statement.Action) && statement.Action.includes("lambda:GetAlias"));
  expect(aliasApis).toEqual([{
    Action: ["lambda:GetAlias", "lambda:UpdateAlias"], Effect: "Allow",
    Resource: { "Fn::GetAtt": [functionId, "Arn"] },
  }]);
});
