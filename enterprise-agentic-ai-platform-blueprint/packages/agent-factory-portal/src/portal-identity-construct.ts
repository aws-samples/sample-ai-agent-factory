/*
 * Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
 * SPDX-License-Identifier: MIT-0
 */
import { Annotations, Duration, RemovalPolicy, Stack } from "aws-cdk-lib";
import {
  AccountRecovery,
  CfnUserPoolGroup,
  ClientAttributes,
  FeaturePlan,
  Mfa,
  OAuthScope,
  ProviderAttribute,
  StandardThreatProtectionMode,
  StringAttribute,
  UserPool,
  UserPoolClient,
  UserPoolClientIdentityProvider,
  UserPoolDomain,
  UserPoolIdentityProviderSaml,
  UserPoolIdentityProviderSamlMetadata,
} from "aws-cdk-lib/aws-cognito";
import { Construct } from "constructs";
import {
  PORTAL_COGNITO_GROUPS,
  PortalEnvironment,
  PortalRole,
} from "./naming";

/** Custom attribute of the user pool that holds a federated user's groups (schema name, without the prefix). */
export const PORTAL_GROUPS_ATTRIBUTE = "groups";
/** The same attribute as a token claim and as the target of the identity provider mapping. */
export const PORTAL_GROUPS_CLAIM = `custom:${PORTAL_GROUPS_ATTRIBUTE}`;
/**
 * The longest value a custom attribute holds. Amazon Cognito stores every group the SAML
 * application sends as one string, and refuses the sign-in when that string is longer.
 */
export const PORTAL_GROUPS_ATTRIBUTE_MAX_LENGTH = 2048;
/**
 * Construct ids of the two app client variants. They differ on purpose: turning the SAML
 * option on or off replaces the client (a new client id) and never updates one in place.
 */
export const PORTAL_LOCAL_CLIENT_ID = "WebClient";
export const PORTAL_WORKFORCE_CLIENT_ID = "WorkforceWebClient";
/** What a signed-in local user may write on their own profile: one attribute the portal never reads. */
export const PORTAL_LOCAL_CLIENT_WRITE_ATTRIBUTES: readonly string[] = ["locale"];
/** What the workforce client writes at sign-in: exactly the attributes the identity provider maps. */
export const PORTAL_WORKFORCE_CLIENT_WRITE_ATTRIBUTES: readonly string[] = ["email", PORTAL_GROUPS_CLAIM];
/** Said at synthesis whenever the SAML option is on. */
export const PORTAL_SAML_GROUPS_LIMIT_NOTE =
  `Portal identity: Amazon Cognito stores all the groups the SAML application sends for a user in one attribute (${PORTAL_GROUPS_CLAIM}) of at most ` +
  `${PORTAL_GROUPS_ATTRIBUTE_MAX_LENGTH} characters, brackets and commas included. A user whose list is longer cannot sign in; the list is never cut. ` +
  "Have the SAML application send only the groups the portal maps to a role (a filter, or an attribute of its own).";
/**
 * Also said at synthesis whenever the SAML option is on: what a federated
 * person's groups are, and so what the role map and the tenant map are keyed
 * by. Measured with AWS IAM Identity Center on 2026-11-30: `${user:groups}`
 * carries the id of each group, never its name, so maps keyed by group names
 * deploy cleanly and leave every person without a role.
 */
export const PORTAL_SAML_GROUP_VALUES_NOTE =
  "Portal identity: with the SAML option on, a person's groups are the values the SAML application sends in the groups attribute. " +
  "AWS IAM Identity Center sends the id of each group in ${user:groups}, not its name. " +
  "Key the portal's role map and tenant map by the values that arrive: with IAM Identity Center, maps keyed by group names give nobody a role, and the portal answers every person 403.";

export interface PortalCognitoIdentityProps {
  readonly environment: PortalEnvironment;
  /** HTTPS origins of the portal (no trailing slash). The first is the primary. */
  readonly portalOrigins: readonly string[];
  /**
   * SAML metadata URL of the workforce identity source, normally the AWS IAM
   * Identity Center application created for the portal. When set, users sign
   * in through it and the user pool holds no passwords of its own.
   *
   * A person's groups are then the values the application sends, and the role map and the
   * tenant map are keyed by those values. AWS IAM Identity Center sends the id of each
   * group in `${user:groups}`, not its name (measured 2026-11-30).
   *
   * Limit: Amazon Cognito stores every group the application sends for a user in one
   * attribute of at most 2,048 characters (brackets and commas included) and refuses the
   * sign-in of a user whose list is longer; it does not cut the list. The stored form was
   * measured as `[<id>, <id>]`: with group ids of 36 characters that is 38 characters a
   * group, so 53 groups fit (2,014 characters) and a 54th does not (2,052). Have the
   * application send only the groups the portal maps to a role. Synthesis repeats the limit
   * as a note whenever the option is on.
   *
   * Turning the option on or off replaces the app client: the client id changes and every
   * session of the earlier client ends.
   */
  readonly samlMetadataUrl?: string;
  /**
   * SAML attribute that carries the user's groups, as the identity source sends them.
   * Defaults to `groups`. AWS IAM Identity Center sends group ids in it, not group names.
   */
  readonly samlGroupsAttribute?: string;
  /** Retain the user pool when the stack is deleted. Defaults to true for prod. */
  readonly retainUserPool?: boolean;
}

/**
 * Amazon Cognito sign-in for the portal: one user pool, one public app client
 * using the authorization code grant with PKCE, a hosted sign-in domain and
 * one group per persona. Workforce identities come from AWS IAM Identity
 * Center over SAML when a metadata URL is supplied.
 *
 * Roles come from groups, and a federated user's groups are the attribute
 * `custom:groups`, so nobody may write that attribute on their own profile.
 * There are two client variants, never both in one deployment:
 *
 * - Local (`WebClient`): password sign-in with SRP. Its tokens can call
 *   UpdateUserAttributes, so it may write `locale` and nothing else.
 * - Workforce (`WorkforceWebClient`): sign-in through the SAML provider only.
 *   Amazon Cognito stores a mapped attribute only when the client the user
 *   signs in through may write it, so this client may write the two mapped
 *   attributes, `email` and `custom:groups`. It issues no token that can use
 *   that: no password or SRP flow, hosted sign-in through the provider only,
 *   and the scope `aws.cognito.signin.user.admin` is not allowed.
 *
 * The two are different resources, so switching replaces the client. A token
 * a local user obtained before the switch belongs to the local client, which
 * could never write `custom:groups` and no longer exists.
 */
export class PortalCognitoIdentity extends Construct {
  readonly userPool: UserPool;
  readonly client: UserPoolClient;
  readonly domain: UserPoolDomain;
  /** OIDC issuer the API's authorizer function and each API function verify a token against. */
  readonly issuer: string;
  /** Hosted sign-in base URL. */
  readonly hostedUiBaseUrl: string;
  /**
   * The user pool's own persona groups, by name, to portal role. A federated
   * person is in none of them unless an administrator adds the profile to
   * one: that person's groups are the values the SAML application sends
   * (group ids with AWS IAM Identity Center), which the deployment maps to
   * roles beside these.
   */
  readonly groupRoleMap: Readonly<Record<string, PortalRole>>;
  /**
   * True when people sign in through the workforce identity source (the SAML
   * option is on). The hosted sign-in then goes straight to that source and
   * the user pool holds no passwords of its own.
   */
  readonly federated: boolean;
  /**
   * Assertion consumer service URL a workforce SAML application posts to.
   * Known before the SAML option is on, so the application can be created
   * first and its metadata URL passed afterwards.
   */
  readonly samlAcsUrl: string;
  /** SAML audience (service provider entity id) of the user pool. */
  readonly samlAudience: string;

  constructor(scope: Construct, id: string, props: PortalCognitoIdentityProps) {
    super(scope, id);
    const stack = Stack.of(this);
    if (props.portalOrigins.length === 0) {
      throw new Error("Portal identity: at least one portal origin is required.");
    }
    const retain = props.retainUserPool ?? props.environment === "prod";
    const federated = props.samlMetadataUrl !== undefined;
    this.federated = federated;

    this.userPool = new UserPool(this, "UserPool", {
      userPoolName: `agenticai-portal-${props.environment}`,
      selfSignUpEnabled: false,
      signInAliases: { email: true },
      signInCaseSensitive: false,
      mfa: Mfa.REQUIRED,
      mfaSecondFactor: { otp: true, sms: false },
      passwordPolicy: {
        minLength: 14,
        requireDigits: true,
        requireLowercase: true,
        requireUppercase: true,
        requireSymbols: true,
        tempPasswordValidity: Duration.days(1),
      },
      accountRecovery: AccountRecovery.EMAIL_ONLY,
      featurePlan: FeaturePlan.PLUS,
      standardThreatProtectionMode: StandardThreatProtectionMode.FULL_FUNCTION,
      // The workforce identity provider maps the user's groups to `custom:groups`, and Amazon
      // Cognito maps only to an attribute the schema already holds. The attribute is defined
      // whether or not SAML is on: a schema attribute can be added to a user pool but never
      // removed or changed, so turning SAML on or off must not touch the schema.
      // 2,048 characters is the most a custom attribute holds. A federated user whose groups,
      // as one bracketed and comma-separated string, are longer than that cannot sign in.
      customAttributes: {
        [PORTAL_GROUPS_ATTRIBUTE]: new StringAttribute({
          mutable: true,
          maxLen: PORTAL_GROUPS_ATTRIBUTE_MAX_LENGTH,
        }),
      },
      deletionProtection: retain,
      removalPolicy: retain ? RemovalPolicy.RETAIN : RemovalPolicy.DESTROY,
    });

    for (const [group, role] of Object.entries(PORTAL_COGNITO_GROUPS)) {
      new CfnUserPoolGroup(this, `Group-${group}`, {
        userPoolId: this.userPool.userPoolId,
        groupName: group,
        description: `Agent Factory Portal persona group (role: ${role}).`,
      });
    }
    this.groupRoleMap = { ...PORTAL_COGNITO_GROUPS };

    let saml: UserPoolIdentityProviderSaml | undefined;
    if (props.samlMetadataUrl !== undefined) {
      if (!/^https:\/\/[^\s]+$/.test(props.samlMetadataUrl)) {
        throw new Error("Portal identity: samlMetadataUrl must be an https URL.");
      }
      saml = new UserPoolIdentityProviderSaml(this, "WorkforceIdentity", {
        userPool: this.userPool,
        name: "workforce",
        metadata: UserPoolIdentityProviderSamlMetadata.url(props.samlMetadataUrl),
        attributeMapping: {
          email: ProviderAttribute.other("email"),
          custom: {
            [PORTAL_GROUPS_CLAIM]: ProviderAttribute.other(props.samlGroupsAttribute ?? "groups"),
          },
        },
      });
    }

    this.domain = this.userPool.addDomain("Domain", {
      cognitoDomain: {
        domainPrefix: `agenticai-portal-${props.environment}-${stack.account}`,
      },
    });

    // Attribute write access belongs to the client a token was issued for, and a value written
    // through one client appears in the tokens of every client. So the two sign-in modes use two
    // different client resources rather than one whose settings change:
    //
    // - Local: a user signs in with SRP and so holds a token that can change that user's own
    //   attributes, as far as this client may write them. The portal shows people by their
    //   email, so the client may write none of the attributes the portal reads. Amazon Cognito
    //   reads an absent list as "every standard and custom attribute", so one attribute the
    //   portal never reads is named, and `custom:groups` (which roles come from) is not.
    // - Workforce: Amazon Cognito stores a mapped attribute at sign-in only when the client may
    //   write it, so this client may write exactly the mapped attributes. No token of this
    //   client can call UpdateUserAttributes: it has no password or SRP flow, its hosted
    //   sign-in offers the provider only, and its scopes leave out aws.cognito.signin.user.admin.
    //
    // Were it one client updated in place, a local user's token from before the switch would
    // gain write access to `custom:groups` with it.
    this.client = this.userPool.addClient(federated ? PORTAL_WORKFORCE_CLIENT_ID : PORTAL_LOCAL_CLIENT_ID, {
      userPoolClientName: federated
        ? `agenticai-portal-web-workforce-${props.environment}`
        : `agenticai-portal-web-${props.environment}`,
      generateSecret: false,
      authFlows: { userSrp: !federated },
      writeAttributes: federated
        ? new ClientAttributes().withStandardAttributes({ email: true }).withCustomAttributes(PORTAL_GROUPS_ATTRIBUTE)
        : new ClientAttributes().withStandardAttributes({ locale: true }),
      preventUserExistenceErrors: true,
      enableTokenRevocation: true,
      accessTokenValidity: Duration.minutes(60),
      idTokenValidity: Duration.minutes(60),
      refreshTokenValidity: Duration.hours(8),
      supportedIdentityProviders: [
        federated
          ? UserPoolClientIdentityProvider.custom("workforce")
          : UserPoolClientIdentityProvider.COGNITO,
      ],
      oAuth: {
        flows: { authorizationCodeGrant: true },
        scopes: [OAuthScope.OPENID, OAuthScope.EMAIL, OAuthScope.PROFILE],
        callbackUrls: props.portalOrigins.map((origin) => `${origin}/auth/callback`),
        logoutUrls: props.portalOrigins.map((origin) => `${origin}/`),
      },
    });
    if (saml) {
      this.client.node.addDependency(saml);
      Annotations.of(this).addInfo(PORTAL_SAML_GROUPS_LIMIT_NOTE);
      Annotations.of(this).addInfo(PORTAL_SAML_GROUP_VALUES_NOTE);
    }

    this.issuer = `https://cognito-idp.${stack.region}.amazonaws.com/${this.userPool.userPoolId}`;
    this.hostedUiBaseUrl = this.domain.baseUrl();
    this.samlAcsUrl = `${this.hostedUiBaseUrl}/saml2/idpresponse`;
    this.samlAudience = `urn:amazon:cognito:sp:${this.userPool.userPoolId}`;
  }
}

export interface PortalEntraIdentityProps {
  /** Microsoft Entra ID tenant (directory) id. */
  readonly tenantId: string;
  /** Application (client) id of the portal single-page application. */
  readonly spaClientId: string;
  /**
   * Audience of the access token the portal API accepts: the application id
   * URI or client id of the API registration.
   */
  readonly apiAudience: string;
  /** Delegated scope the single-page application requests for the API. */
  readonly apiScope: string;
  /** Entra app role or group object id to portal role. */
  readonly groupRoleMap: Readonly<Record<string, PortalRole>>;
}

const GUID = /^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$/;

/** Validates Entra settings and derives the issuer and its signing keys' location; creates no AWS resource. */
export function resolvePortalEntraIdentity(props: PortalEntraIdentityProps): {
  readonly issuer: string;
  readonly audience: readonly string[];
  /** Where the tenant publishes its token signing keys. */
  readonly jwksUrl: string;
} {
  if (!GUID.test(props.tenantId)) {
    throw new Error("Portal identity: Entra tenantId must be a GUID.");
  }
  if (!GUID.test(props.spaClientId)) {
    throw new Error("Portal identity: Entra spaClientId must be a GUID.");
  }
  if (props.apiAudience.trim().length === 0 || props.apiScope.trim().length === 0) {
    throw new Error("Portal identity: Entra apiAudience and apiScope are required.");
  }
  if (Object.keys(props.groupRoleMap).length === 0) {
    throw new Error(
      "Portal identity: Entra groupRoleMap must map at least one app role or group to a portal role.",
    );
  }
  return {
    issuer: `https://login.microsoftonline.com/${props.tenantId}/v2.0`,
    audience: [props.apiAudience],
    jwksUrl: `https://login.microsoftonline.com/${props.tenantId}/discovery/v2.0/keys`,
  };
}
