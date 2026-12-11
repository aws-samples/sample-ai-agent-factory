# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Live checks of workforce sign-in to the Agent Factory Portal over SAML, and of who can write the groups.

With the SAML option the portal's user pool takes a person's groups from the
identity provider's assertion and stores them in the attribute
`custom:groups`. A portal role follows from those groups, so two things must
hold: the groups arrive as the API reads them, and nobody can write that
attribute on their own profile. This module proves both on a deployed portal,
with AWS IAM Identity Center as the SAML identity provider.

Two modes (PORTAL_FEDERATED), because a portal is deployed in one sign-in mode at a time:

  saml    the portal stage is deployed with agenticai/portalSamlMetadataUrl.
          The module signs each test person in through the hosted sign-in
          address with a browser (Playwright), exactly as the portal's web
          application sends them, and checks the tokens and the API's answers.
  local   the portal stage is deployed without the SAML option. The module
          checks that a local user cannot write `custom:groups`, and that the
          API ignores the attribute on a local user even when an administrator
          has set it.

Every refusal has its positive twin in the same run:

  saml
    a developer contains                   -> 403   a security responder contains      -> 200
    the person who contained releases      -> 403   a second responder releases        -> 200
    a person in no mapped group            -> no access   a person in a mapped group   -> its role
    a person not assigned to the
      application gets no token                     an assigned person gets tokens
    a local user, with the right password,
      on the workforce client (SRP, password,
      administrator's password flow)       -> refused   a refresh with a federated
                                                        refresh token              -> tokens
    a federated access token, from the
      sign-in or from a refresh, writes
      custom:groups                        -> refused   the same token reads the
                                                        user's own profile claims  -> 200
    a local user's tokens from before the
      switch: write custom:groups, refresh -> refused   (before the switch the same
                                                        token wrote `locale`)
  local
    a local user writes custom:groups      -> refused   the same token writes `locale` -> accepted
    custom:groups set by an administrator
      on a local user gives no role                  cognito:groups of the same pool do

It records the exact text Amazon Cognito stores in `custom:groups` for a
person in one group and for a person in two, and whether Identity Center
sent group ids or names, so that the role map can be written with certainty.

In both modes it reads the `config.json` the web application starts from,
through the portal's own address and without a token: the key
`federatedSignIn` is there, and true, in `saml` mode, and absent in `local`
mode. The web application words its sign-in by it.

WHAT IT CHANGES. In `saml` mode the test people exist in Identity Center
already (see below). Signing in creates their user profiles in the user pool,
as any first sign-in does; the module deletes exactly those profiles at the
end. It creates one local user whose name carries the run's marker, to show
that no password flow gives it a token, and deletes it. The contain and
release check is opt-in by its own variable (PORTAL_FEDERATED_CONTAIN=1),
touches only a Runtime tagged `portal-containment-test` = `allowed`, and lifts
its block in a `finally` block, and only a block that its own contain
placed. In `local` mode it creates three users whose names carry the marker
and removes exactly those.

HOW IT IS PUT BACK, WHATEVER ENDS THE RUN. The users, the profiles and the
contain are written to a state file (portal-live-recover-federated-<mode>-<run>.json
in the report directory) before they are made. A profile is on record from
before its sign-in, by the person's address, and by its name as soon as the
tokens are there: a sign-in that fails half-way leaves no profile of the
people who signed in before it. Each removal is repeated with growing pauses
for up to 30 minutes and says how to do the same by hand. Ctrl-C, `kill` and
a closed terminal end the run with its cleanup. After `kill -9` run

    python3 tests/integration/portal_live_recover.py <state file> --execute

The next run refuses to start while such a file is left.

Configuration: PORTAL_API_BASE_URL, PORTAL_REGION, PORTAL_ENVIRONMENT, and

  PORTAL_FEDERATED=saml|local           opt in to this module, and the mode
  PORTAL_STACK_NAME                     optional (default AgenticAI-AgentFactoryPortal-<environment>).
                                        The user pool, the app client and the hosted
                                        sign-in address are read from the stack's
                                        outputs at each run: the app client is replaced
                                        when the SAML option is switched on or off.
  PORTAL_FEDERATED_PERSONAS             saml: a JSON file of the test people (below)
  PORTAL_FEDERATED_HEADED=1             saml: show the browser and give a person five
                                        minutes at each sign-in to finish a step the
                                        module does not know (an MFA prompt)
  PORTAL_FEDERATED_CONTAIN=1            saml: also contain and release
  PORTAL_CONTAINMENT_RUNTIME_ARN        with the one above: the tagged validation Runtime
  PORTAL_CONTAINMENT_AGENT_ID           optional: the agent's id in GET /agents
  PORTAL_FEDERATED_KEEP_LOCAL=<file>    local: keep one local user and write its tokens
                                        to this file, for the check after the switch
  PORTAL_FEDERATED_LOCAL_TOKENS=<file>  saml: that file; the user is removed afterwards
  PORTAL_LIVE_REPORT_DIR                optional: where figures, screenshots and the state
                                        file are written (default: the temporary directory,
                                        never the current one: a screenshot shows the test
                                        people's names)

The personas file:

  {"groups": {"security": {"id": "...", "name": "..."}, "developer": {"id": "...", "name": "..."}},
   "users": {"security_a": {"username": "...", "password": "...", "totp_secret": null},
             "security_b": {...}, "developer": {...}, "both": {...}, "nogroup": {...}, "unassigned": {...}}}

  A person's `email` is optional: the address the identity provider sends for
  them (default: the username, with `@example.com` added when it holds no `@`).
  The module looks for a profile by it when a sign-in ended before its tokens.

  security_a, security_b   members of the group mapped to the role `security`
  developer                member of the group mapped to the role `developer`
  both                     member of both groups
  nogroup                  assigned to the SAML application, member of neither group
  unassigned               not assigned to the SAML application

The role map of the deployment (agenticai/portalGroupRoleMap) must map the
`security` group to `security` and the `developer` group to `developer`, by
the value Identity Center sends (map both the id and the name when unsure),
and the tenant map must give the `security` group the Runtime's tenant.

Sign-in needs the Python package `playwright` and its Chromium browser. The
person's password, and the code of an authenticator when the personas file
holds its secret, are typed by the module; nothing else is. Neither is ever
printed. The Platform credentials need cognito-idp:ListUsers on the user
pool in `saml` mode, to find the profile of a sign-in that was cut off.

A person the identity provider does not let into the application (one who
is not assigned to it, or who is in no group at all while groups are
mapped) is shown a page of AWS IAM Identity Center headed "Application sign
in error", and nothing is sent to the user pool. The module knows that page
and ends such a sign-in at once, with what the page says, where it would
otherwise wait out its 90 seconds for a callback that cannot come.
"""
from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import os
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

import pytest

pytestmark = pytest.mark.integration

API = os.environ.get("PORTAL_API_BASE_URL", "").rstrip("/")
MODE = os.environ.get("PORTAL_FEDERATED", "")
if not API or MODE not in ("saml", "local"):
    pytest.skip("PORTAL_API_BASE_URL and PORTAL_FEDERATED=saml or local are not set", allow_module_level=True)

_SPEC = importlib.util.spec_from_file_location("portal_live_support", Path(__file__).with_name("portal_live_support.py"))
support = importlib.util.module_from_spec(_SPEC)
sys.modules["portal_live_support"] = support
_SPEC.loader.exec_module(support)

REGION = support.required("PORTAL_REGION")
ENVIRONMENT = os.environ.get("PORTAL_ENVIRONMENT", "nonprod")
STACK = os.environ.get("PORTAL_STACK_NAME") or f"AgenticAI-AgentFactoryPortal-{ENVIRONMENT}"
HEADED = support.opted_in("PORTAL_FEDERATED_HEADED")
CONTAIN = support.opted_in("PORTAL_FEDERATED_CONTAIN")
KEEP_LOCAL = os.environ.get("PORTAL_FEDERATED_KEEP_LOCAL", "")
LOCAL_TOKENS = os.environ.get("PORTAL_FEDERATED_LOCAL_TOKENS", "")

RUN = uuid.uuid4().hex[:10]
MARKER = f"portal-live-{RUN}"
# The name the portal gives its SAML identity provider. The recovery command knows a federated profile by it.
PROVIDER = support.FEDERATED_PROVIDER
GROUPS_ATTRIBUTE = "custom:groups"
# The key of the published config.json that says that people sign in through the workforce identity source
# (PORTAL_FEDERATED_SIGN_IN_KEY of the portal stack). It is written only then.
FEDERATED_SIGN_IN_KEY = "federatedSignIn"
SCOPES = "openid email profile"
ADMIN_SCOPE = "aws.cognito.signin.user.admin"
# Who must get tokens, and the portal role each one's groups give.
EXPECTED_ROLE = {"security_a": "security", "security_b": "security", "developer": "developer", "both": "security"}
MEMBERSHIP = {"security_a": ["security"], "security_b": ["security"], "developer": ["developer"], "both": ["security", "developer"]}
PEOPLE = (*EXPECTED_ROLE, "nogroup", "unassigned")
SIGN_IN_SECONDS = 90
PERSON_SECONDS = 300
SIGNED_IN_PAGE = "<html><body>portal live validation: signed in</body></html>"

from botocore.exceptions import ClientError  # noqa: E402


def _refused(call) -> str:
    """What the service said when it refused a call that must be refused. Fails when the call is accepted."""
    with pytest.raises(ClientError) as refused:
        call()
    return support.error_text(refused.value)


def _outcome(call) -> str:
    """`accepted`, or what the service said when it refused. For a call whose answer is recorded and not judged."""
    try:
        call()
    except ClientError as error:
        return support.error_text(error)
    return "accepted"


def _attributes(idp, pool: str, username: str) -> dict[str, str]:
    return {a["Name"]: a["Value"] for a in idp.admin_get_user(UserPoolId=pool, Username=username)["UserAttributes"]}


@pytest.fixture(scope="module")
def deployment(platform_session):
    """The user pool, the app client and the hosted sign-in address, read from the stack as it is now."""
    support.refuse_leftovers(API)
    outputs = support.stack_outputs(platform_session.client("cloudformation", region_name=REGION), STACK)
    idp = platform_session.client("cognito-idp", region_name=REGION)
    pool, client_id = outputs["PortalUserPoolId"], outputs["PortalUserPoolClientId"]
    client = idp.describe_user_pool_client(UserPoolId=pool, ClientId=client_id)["UserPoolClient"]
    workforce = "ALLOW_USER_SRP_AUTH" not in client.get("ExplicitAuthFlows", [])
    if MODE == "saml" and not workforce:
        raise RuntimeError(f"{STACK} is deployed for local sign-in; deploy it with agenticai/portalSamlMetadataUrl, or run PORTAL_FEDERATED=local")
    if MODE == "local" and workforce:
        raise RuntimeError(f"{STACK} is deployed with the SAML option; run PORTAL_FEDERATED=saml")
    report: dict = {"run": MARKER, "mode": MODE, "stack": STACK}
    # What the module changes is on record in the state file before it is changed, so that a run
    # that is killed can still be put back (portal_live_recover.py).
    journal = support.Journal(
        f"federated-{MODE}",
        MARKER,
        {
            "api": API,
            "region": REGION,
            "stack": STACK,
            "pool": pool,
            "runtime_arn": os.environ.get("PORTAL_CONTAINMENT_RUNTIME_ARN") if CONTAIN else None,
            "platform_account": platform_session.client("sts").get_caller_identity()["Account"],
            "credentials": {"platform": support.credential_source("PLATFORM"), "cell": support.credential_source("WORKLOAD")},
        },
    )
    with support.cleanup_on_termination():
        try:
            yield {
                "idp": idp,
                "pool": pool,
                "client_id": client_id,
                "client": client,
                "hosted": outputs["PortalSamlAcsUrl"].removesuffix("/saml2/idpresponse"),
                "acs": outputs["PortalSamlAcsUrl"],
                "redirect": outputs["PortalUrl"].rstrip("/") + "/auth/callback",
                "portal": outputs["PortalUrl"].rstrip("/"),
                "audience": outputs["PortalSamlAudience"],
                "report": report,
                "journal": journal,
            }
        finally:
            support.in_turn(lambda: support.write_report(f"federated-{MODE}", report), journal.close)


def test_the_app_client_is_the_one_for_this_mode(deployment):
    """What the client allows, read from the service. The rest of the module proves that it behaves so."""
    client = deployment["client"]
    written = sorted(client.get("WriteAttributes", []))
    deployment["report"]["client"] = {
        "name": client.get("ClientName"),
        "flows": sorted(client.get("ExplicitAuthFlows", [])),
        "providers": sorted(client.get("SupportedIdentityProviders", [])),
        "scopes": sorted(client.get("AllowedOAuthScopes", [])),
        "write_attributes": written,
    }
    assert ADMIN_SCOPE not in client.get("AllowedOAuthScopes", []), "the hosted sign-in hands out tokens that can change the user's profile"
    if MODE == "saml":
        assert client.get("SupportedIdentityProviders") == [PROVIDER], client.get("SupportedIdentityProviders")
        assert client.get("ExplicitAuthFlows") == ["ALLOW_REFRESH_TOKEN_AUTH"], client.get("ExplicitAuthFlows")
        # Exactly what the provider maps: a mapped attribute is stored only when the client may write it.
        assert written == [GROUPS_ATTRIBUTE, "email"], written
    else:
        assert "ALLOW_USER_SRP_AUTH" in client["ExplicitAuthFlows"]
        assert written and GROUPS_ATTRIBUTE not in written, f"the local client may write {written}"
    # The published configuration tells the web application which of the two sign-ins the deployment has,
    # so that it words its sign-in for it: the key is there, and true, exactly when people sign in through
    # the workforce identity source. An absent key says that the user pool signs people in itself.
    published = support.published_configuration(deployment["portal"])
    told = published.get(FEDERATED_SIGN_IN_KEY, "absent")
    deployment["report"]["published_configuration"] = {FEDERATED_SIGN_IN_KEY: told}
    if MODE == "saml":
        assert told is True, f"people sign in through the workforce identity source, and config.json says {FEDERATED_SIGN_IN_KEY}: {told!r}"
    else:
        assert told == "absent", f"the user pool signs people in itself, and config.json says {FEDERATED_SIGN_IN_KEY}: {told!r}"


# --- local mode --------------------------------------------------------------------------


@pytest.fixture(scope="module")
def local(deployment):
    if MODE != "local":
        pytest.skip("PORTAL_FEDERATED=local is not set")
    personas = support.LocalPersonas(deployment["idp"], deployment["pool"], deployment["client_id"], MARKER, deployment["journal"])
    kept: list[str] = []
    try:
        personas.add("developer", "product-teams")
        personas.add("planted", "product-teams")
        personas.add("security", "security-and-risk")
        yield {"personas": personas, "kept": kept}
    finally:
        # A user that is kept is on record in the file its tokens were written to; the saml run removes it.
        support.insist(
            lambda: personas.remove(keep=tuple(kept)),
            "deleting this run's users",
            by_hand=f"Delete them by hand: the users of the pool {deployment['pool']} whose names begin with {MARKER}-.",
        )


def _refresh(deployment, refresh_token: str, client_id: str | None = None) -> dict:
    return support.refresh(deployment["idp"], client_id or deployment["client_id"], refresh_token)


def _me(token: str | None):
    return support.api_call(API, "GET", "/users/me", token)


def test_a_local_user_cannot_write_the_groups_attribute(deployment, local):
    idp, developer = deployment["idp"], local["personas"].results["developer"]
    access = developer["AccessToken"]
    assert ADMIN_SCOPE in support.claims_of(access).get("scope", ""), "this token is the kind that may change its user's profile"
    # Refused: the attribute that roles come from.
    said = _refused(
        lambda: idp.update_user_attributes(AccessToken=access, UserAttributes=[{"Name": GROUPS_ATTRIBUTE, "Value": "[security-and-risk]"}])
    )
    # Twin: the same token changes an attribute the client may write.
    idp.update_user_attributes(AccessToken=access, UserAttributes=[{"Name": "locale", "Value": "en"}])
    stored = {a["Name"]: a["Value"] for a in idp.get_user(AccessToken=access)["UserAttributes"]}
    assert stored.get("locale") == "en" and GROUPS_ATTRIBUTE not in stored, stored
    fresh = _refresh(deployment, developer["RefreshToken"])
    assert GROUPS_ATTRIBUTE not in support.claims_of(fresh["IdToken"])
    status, me = _me(fresh["IdToken"])
    assert status == 200 and me["portal_role"] == "developer" and not me["can_contain"], me
    deployment["report"]["local_write"] = {"refused_with": said, "locale_written": True}

    if KEEP_LOCAL:
        # For the check after the SAML option is switched on: this user's tokens, from before.
        document = json.dumps(
            {
                "client_id": deployment["client_id"],
                "pool": deployment["pool"],
                "username": developer["Username"],
                "access_token": fresh["AccessToken"],
                "refresh_token": developer["RefreshToken"],
                "wrote_locale_before_the_switch": True,
                "write_of_groups_refused_before_the_switch_with": said,
            }
        )
        # For its owner only from the first byte: the file holds tokens.
        with os.fdopen(os.open(KEEP_LOCAL, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as handle:
            handle.write(document)
        os.chmod(KEEP_LOCAL, 0o600)
        local["kept"].append(developer["Username"])
        support.tell(f"kept {developer['Username']} and wrote its tokens to {KEEP_LOCAL}; the saml run removes the user")


def test_the_api_ignores_the_groups_attribute_on_a_local_user(deployment, local):
    """The second layer. An administrator can set the attribute on anyone; a local user gains nothing by it."""
    idp, personas = deployment["idp"], local["personas"]
    planted = personas.results["planted"]
    idp.admin_update_user_attributes(
        UserPoolId=deployment["pool"],
        Username=planted["Username"],
        UserAttributes=[{"Name": GROUPS_ATTRIBUTE, "Value": "[security-and-risk, platform-engineering]"}],
    )
    fresh = _refresh(deployment, planted["RefreshToken"])
    claims = support.claims_of(fresh["IdToken"])
    stored = _attributes(idp, deployment["pool"], planted["Username"])
    assert stored.get(GROUPS_ATTRIBUTE), "the administrator's write did not store the attribute"
    assert "identities" not in claims
    # Whether a local user's token carries the attribute at all depends on what the client may
    # read. It is recorded: when the claim is absent the API never sees it, and when it is there
    # the API must ignore it.
    status, me = _me(fresh["IdToken"])
    assert status == 200 and me["portal_role"] == "developer", me
    assert not me["can_contain"] and "security-and-risk" not in me["groups"], me
    # Twin: the pool's own groups do give a role.
    status, responder = _me(personas.id_token("security"))
    assert status == 200 and responder["portal_role"] == "security" and responder["can_contain"], responder
    deployment["report"]["local_attribute_ignored"] = {
        "stored": stored[GROUPS_ATTRIBUTE],
        "claim_in_the_id_token": claims.get(GROUPS_ATTRIBUTE),
        "role": me["portal_role"],
    }


# --- saml mode: sign-in through the hosted sign-in address ---------------------------------

USERNAME_FIELD = (
    "input[type='email']:visible, input[name='username']:visible, input[autocomplete='username']:visible, input[type='text']:visible"
)
PASSWORD_FIELD = "input[type='password']:visible"
CODE_FIELD = (
    "input[autocomplete='one-time-code']:visible, input[inputmode='numeric']:visible, "
    "input[name*='code' i]:visible, input[type='tel']:visible, input[type='text']:visible"
)


def _identity_center_sign_in(page, person: dict, captured: dict, seconds: int) -> None:
    """Type the person's name and password into the identity provider's sign-in pages.

    The pages are AWS IAM Identity Center's and are not under the portal's
    control, so the fields are found by kind and not by id. A step this does
    not know (an MFA prompt without a stored secret) is left to a person when
    the browser is shown.

    It returns when the callback was captured, when the identity provider's
    page says that it refuses the person (`captured["refused"]` then holds
    why: no callback will ever come), or when `seconds` have passed.
    """
    from playwright.sync_api import Error as BrowserError

    typed_name = typed_password = False
    codes: list[str] = []
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline and "url" not in captured:
        try:
            if not typed_name and page.locator(USERNAME_FIELD).count():
                field = page.locator(USERNAME_FIELD).first
                field.fill(person["username"])
                field.press("Enter")
                typed_name = True
            elif typed_name and not typed_password and page.locator(PASSWORD_FIELD).count():
                field = page.locator(PASSWORD_FIELD).first
                field.fill(person["password"])
                field.press("Enter")
                typed_password = True
            elif (
                typed_password
                and person.get("totp_secret")
                and len(codes) < 2
                and not page.locator(PASSWORD_FIELD).count()
                and page.locator(CODE_FIELD).count()
            ):
                import pyotp

                # A code is good once: a second try waits for the next one.
                code = pyotp.TOTP(person["totp_secret"]).now()
                if code not in codes:
                    field = page.locator(CODE_FIELD).first
                    field.fill(code)
                    field.press("Enter")
                    codes.append(code)
            else:
                # Nothing to fill in and no callback yet. The identity provider may have refused the person.
                refusal = support.sign_in_refusal(page.inner_text("body"))
                if refusal:
                    captured["refused"] = refusal
                    return
        except BrowserError:
            pass  # the page was navigating; look again
        page.wait_for_timeout(1000)


def _hosted_sign_in(browser, deployment, name: str, person: dict, shots: Path, seconds: int) -> dict:
    """Sign one person in as the web application does: authorization code with PKCE at the hosted sign-in address.

    The portal's own callback address is the only one the client allows. The
    code must reach this function and not the portal's web application, which
    would try to exchange it. So the identity provider's answer to the user
    pool is sent on from here, and the user pool's redirect to the portal is
    read and not followed. Should the browser reach the portal anyway, every
    request to it is answered here or dropped: its application never runs.
    """
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(16)
    query = urllib.parse.urlencode(
        {
            "identity_provider": PROVIDER,
            "response_type": "code",
            "client_id": deployment["client_id"],
            "redirect_uri": deployment["redirect"],
            "scope": SCOPES,
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )
    redirect, acs = deployment["redirect"], deployment["acs"]
    portal = "{0.scheme}://{0.netloc}/".format(urllib.parse.urlsplit(redirect))
    context = browser.new_context()
    page = context.new_page()
    captured: dict = {}

    def is_callback(url: str) -> bool:
        return url.split("?", 1)[0].split("#", 1)[0] == redirect

    def from_the_identity_provider(route) -> None:
        # The assertion, posted to the user pool. The user pool answers with a redirect to the
        # portal's callback that carries the code, or an error. A browser does not let a redirect
        # be stopped, so the request is sent from here and its answer is read.
        try:
            response = route.fetch(max_redirects=0)
        except Exception:  # noqa: BLE001 - let the browser send it; the routes below still keep the portal out
            route.continue_()
            return
        location = response.headers.get("location", "")
        if 300 <= response.status < 400 and is_callback(location):
            captured["url"] = location
            route.fulfill(status=200, content_type="text/html", body=SIGNED_IN_PAGE)
        else:
            # Not the callback: an error page, or a step in between. The browser gets the answer as it came.
            captured["user_pool_answered"] = f"{response.status} {urllib.parse.urlsplit(location).path}".strip()
            route.fulfill(response=response)

    def at_the_portal(route) -> None:
        if is_callback(route.request.url):
            captured.setdefault("url", route.request.url)
            route.fulfill(status=200, content_type="text/html", body=SIGNED_IN_PAGE)
        else:
            route.abort()

    def navigated(frame) -> None:
        if frame == page.main_frame and is_callback(frame.url):
            captured.setdefault("url", frame.url)

    context.route(lambda url: url.split("?", 1)[0] == acs, from_the_identity_provider)
    context.route(lambda url: url.startswith(portal), at_the_portal)
    page.on("framenavigated", navigated)
    try:
        began = time.monotonic()
        page.goto(f"{deployment['hosted']}/oauth2/authorize?{query}", wait_until="domcontentloaded")
        _identity_center_sign_in(page, person, captured, seconds)
        took = round(time.monotonic() - began, 1)
        page.screenshot(path=str(shots / f"portal-live-federated-{name}.png"))
        if "url" not in captured:
            host = urllib.parse.urlparse(page.url).hostname or ""
            text = f"{captured.get('user_pool_answered', '')} {page.inner_text('body')[:300]}".strip()
            # `refused_with`: what the identity provider's page said when it turned the person away, else None
            # (the sign-in then ran out of its time). `seconds`: how long the sign-in was waited for.
            return {"tokens": None, "ended_at_host": host, "page_text": text, "refused_with": captured.get("refused"), "seconds": took}
    finally:
        context.close()
    returned = urllib.parse.parse_qs(urllib.parse.urlparse(captured["url"]).query)
    if "code" not in returned:
        # The user pool refused the assertion and says why in the callback's own parameters.
        return {"tokens": None, "ended_at_host": "callback", "page_text": json.dumps({k: v for k, v in returned.items() if k != "state"})[:500]}
    assert returned.get("state") == [state], "the callback carried another state than the request"
    form = urllib.parse.urlencode(
        {
            "grant_type": "authorization_code",
            "client_id": deployment["client_id"],
            "code": returned["code"][0],
            "redirect_uri": redirect,
            "code_verifier": verifier,
        }
    ).encode()
    request = urllib.request.Request(f"{deployment['hosted']}/oauth2/token", data=form, method="POST")
    request.add_header("Content-Type", "application/x-www-form-urlencoded")
    request.add_header("User-Agent", support.USER_AGENT)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return {"tokens": json.loads(response.read())}
    except urllib.error.HTTPError as error:
        return {"tokens": None, "ended_at_host": "token endpoint", "page_text": f"{error.code} {error.read().decode('utf-8', 'replace')[:300]}"}


@pytest.fixture(scope="module")
def federated(deployment):
    """Every test person signed in once through the hosted sign-in address, and what each sign-in gave."""
    if MODE != "saml":
        pytest.skip("PORTAL_FEDERATED=saml is not set")
    from playwright.sync_api import sync_playwright

    document = json.loads(Path(support.required("PORTAL_FEDERATED_PERSONAS")).read_text())
    people, groups = document["users"], document["groups"]
    missing = [name for name in PEOPLE if name not in people]
    if missing or not {"security", "developer"} <= set(groups):
        raise RuntimeError(f"the personas file lacks {missing or 'the two groups'}")
    without_password = [name for name in PEOPLE if not people[name].get("password_set", True)]
    if without_password:
        raise RuntimeError(f"these people have no password yet: {without_password}. Run the setup helper's `passwords` step first")
    for name in PEOPLE:
        if people[name].get("totp_secret"):
            import pyotp

            try:
                pyotp.TOTP(people[name]["totp_secret"]).now()
            except Exception as error:  # noqa: BLE001 - said before a browser is opened
                raise RuntimeError(f"the authenticator secret of {name} in the personas file cannot be used: {error}") from error
    # Screenshots show the identity provider's pages with the test people's names. They go where
    # the reports go, never into the directory the run was started from.
    shots = support.report_directory()
    idp, pool, journal = deployment["idp"], deployment["pool"], deployment["journal"]
    addresses = [_address(people[name]) for name in PEOPLE]
    results: dict[str, dict] = {}
    profiles: list[str] = []

    def remove_profiles() -> None:
        # The profiles the sign-ins created in the user pool, and nothing else: each is a federated
        # profile of this module's provider. Identity Center itself is left to its setup helper.
        def gone(username: str) -> None:
            profiles.remove(username)
            journal.note("federated_users", usernames=list(profiles))

        support.delete_users(idp, pool, [u for u in profiles if u.lower().startswith(f"{PROVIDER}_")], gone)
        # A profile whose name was never learned, because its sign-in ended after the user pool had
        # taken the assertion and before the tokens: it is looked for by the person's address.
        cut_off = len(results) < len(PEOPLE) or any(
            not result["tokens"] and result.get("ended_at_host") in ("callback", "token endpoint") for result in results.values()
        )
        try:
            strays = support.federated_profiles(idp, pool, PROVIDER, addresses)
        except Exception as error:  # noqa: BLE001
            if cut_off or support.error_code(error) not in support.NO_USE_WAITING:
                raise
            # These credentials may not search the user pool. No sign-in was cut off, so none is expected.
            support.tell(
                "the user pool could not be searched for profiles of the test people (cognito-idp:ListUsers is not allowed). "
                "None is expected: every sign-in ended with its tokens, or before the user pool was reached"
            )
            strays = []
        support.delete_users(idp, pool, strays)
        journal.done("federated_users")

    # On record before the first sign-in: a sign-in creates the person's profile in the user pool.
    journal.intend("federated_users", "federated_users", pool=pool, provider=PROVIDER, usernames=[], addresses=addresses)
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=not HEADED)
            try:
                for name in PEOPLE:
                    seconds = PERSON_SECONDS if HEADED and name != "unassigned" else SIGN_IN_SECONDS
                    results[name] = _hosted_sign_in(browser, deployment, name, people[name], shots, seconds)
                    if results[name]["tokens"]:
                        # Noted as soon as it is known: a later sign-in that raises must not leave
                        # this person's profile behind.
                        results[name]["id"] = support.claims_of(results[name]["tokens"]["id_token"])
                        profiles.append(results[name]["id"]["cognito:username"])
                        journal.note("federated_users", usernames=list(profiles))
            finally:
                browser.close()
        yield {"people": people, "groups": groups, "results": results}
    finally:
        support.insist(
            remove_profiles,
            "deleting the user pool profiles of the test people",
            by_hand=f"Delete them by hand: the users of the pool {pool} whose names begin with {PROVIDER}_ and whose address is a test person's.",
        )


def _address(person: dict) -> str:
    """The address the identity provider sends for a test person, which the user pool stores on the person's profile."""
    return person.get("email") or (person["username"] if "@" in person["username"] else f"{person['username']}@example.com")


def _tokens(federated, name: str) -> dict:
    result = federated["results"][name]
    # The host of the hosted sign-in page holds the account id, and a page can quote anything.
    ended = support.redact(f"{result.get('ended_at_host')}: {result.get('page_text')}")
    assert result["tokens"], f"{name} did not get through the sign-in: ended at {ended}"
    return result["tokens"]


def test_an_assigned_person_gets_tokens_and_an_unassigned_one_does_not(deployment, federated):
    for name in EXPECTED_ROLE:
        tokens = _tokens(federated, name)
        assert {"id_token", "access_token", "refresh_token"} <= set(tokens), sorted(tokens)
    unassigned = federated["results"]["unassigned"]
    assert unassigned["tokens"] is None, "a person who is not assigned to the SAML application was signed in"
    deployment["report"]["unassigned"] = {key: unassigned.get(key) for key in ("ended_at_host", "page_text", "refused_with", "seconds")}


def test_a_federated_token_carries_the_groups_as_the_api_reads_them(deployment, federated):
    """Records the exact text Amazon Cognito stores, and proves the product's parser reads it."""
    provider = support.product("portal_api.identity.provider")
    idp, groups = deployment["idp"], federated["groups"]
    recorded: dict = {}
    sent_as = set()
    for name, members in MEMBERSHIP.items():
        claims = support.claims_of(_tokens(federated, name)["id_token"])
        identities = claims.get("identities")
        assert identities, f"{name}: the token has no identities claim, so the API would not read its groups"
        assert identities[0]["providerName"] == PROVIDER, identities
        text = claims.get(GROUPS_ATTRIBUTE)
        assert isinstance(text, str) and text, f"{name}: the token has no {GROUPS_ATTRIBUTE}"
        stored = _attributes(idp, deployment["pool"], claims["cognito:username"])
        assert stored.get(GROUPS_ATTRIBUTE) == text, "the token's claim is not the stored attribute"
        parsed = provider.parse_saml_groups(text)
        # Recorded before it is judged: the text is what this check is run for.
        recorded[name] = {
            "stored_text": text,
            "parsed": list(parsed),
            "groups": len(members),
            "provider_type": identities[0].get("providerType"),
            "username_begins_with_the_provider": claims["cognito:username"].lower().startswith(f"{PROVIDER}_"),
            "subject_is_the_identity_store_user_id": identities[0].get("userId") == federated["people"][name].get("id"),
        }
        deployment["report"]["custom_groups"] = {"by_person": recorded}
        ids, names = [groups[m]["id"] for m in members], [groups[m]["name"] for m in members]
        if sorted(parsed) == sorted(ids):
            sent_as.add("ids")
        elif sorted(parsed) == sorted(names):
            sent_as.add("names")
        else:
            raise AssertionError(f"{name}: {text!r} parses to {parsed}, neither the ids {ids} nor the names {names} of its groups")
    assert len(sent_as) == 1, sent_as
    assert len(recorded["both"]["parsed"]) == 2, "two groups were not read as two"
    deployment["report"]["custom_groups"]["identity_center_sends"] = sent_as.pop()
    support.tell(f"custom:groups as stored: {json.dumps(support.scrub(recorded))}")


def test_roles_follow_the_groups_and_no_group_means_no_access(deployment, federated):
    roles = {}
    for name, role in EXPECTED_ROLE.items():
        status, me = _me(_tokens(federated, name)["id_token"])
        assert status == 200 and me["portal_role"] == role, (name, status, me)
        assert me["can_contain"] is (role == "security"), (name, me)
        assert me["identity_provider"] == "cognito", me
        roles[name] = role
    # A person in both groups has the higher of the two roles, and the API read both groups. Amazon
    # Cognito also puts every federated user into a group of the user pool that is named after the
    # pool and the provider (`<user pool id>_workforce`), and the token carries it in cognito:groups.
    # That one is the user pool's own and no group of the person: the profile lists the groups that
    # were sent, and nothing else.
    both = _tokens(federated, "both")["id_token"]
    sent = support.product("portal_api.identity.provider").parse_saml_groups(support.claims_of(both)[GROUPS_ATTRIBUTE])
    read = _me(both)[1]["groups"]
    automatic = f"{deployment['pool']}_{PROVIDER}"
    listed = "the user pool's own group is among them" if automatic in read else "they are not the two that were sent"
    assert len(sent) == 2 and sorted(read) == sorted(sent), f"the profile of the person in both groups lists {len(read)} groups, and {listed}: {read}"
    in_the_token = automatic in (support.claims_of(both).get("cognito:groups") or [])
    # A person the application lets in and no mapped group names. Either the user pool signs them
    # in and the API refuses them, or the sign-in itself ends without tokens; both are no access.
    nobody = federated["results"]["nogroup"]
    if nobody["tokens"]:
        status, body = _me(nobody["tokens"]["id_token"])
        assert status == 403, (status, body)
        outcome = {"signed_in": True, "api": status, "claim": support.claims_of(nobody["tokens"]["id_token"]).get(GROUPS_ATTRIBUTE)}
    else:
        outcome = {"signed_in": False, **{key: nobody.get(key) for key in ("ended_at_host", "page_text", "refused_with", "seconds")}}
    assert _me(None)[0] == 401
    deployment["report"]["roles"] = {**roles, "nogroup": outcome}
    # What the token of a federated person carries beside the groups that were sent, and the profile does not list.
    deployment["report"]["the_user_pools_own_group"] = {"in_the_token": in_the_token, "in_the_profile": False}


def test_a_local_user_gets_no_token_on_the_workforce_client_and_a_federated_refresh_does(deployment, federated):
    """With the SAML option on, no password flow is open: a local user of the pool cannot sign in at all."""
    from pycognito.aws_srp import AWSSRP

    idp, pool, client_id = deployment["idp"], deployment["pool"], deployment["client_id"]
    email, secret = f"{MARKER}-local@example.com", support.password()
    refused: dict[str, str] = {}
    # On record before it exists.
    deployment["journal"].intend("local_user", "users", pool=pool, usernames=[email])
    idp.admin_create_user(
        UserPoolId=pool,
        Username=email,
        MessageAction="SUPPRESS",
        UserAttributes=[{"Name": "email", "Value": email}, {"Name": "email_verified", "Value": "true"}],
    )
    try:
        idp.admin_set_user_password(UserPoolId=pool, Username=email, Password=secret, Permanent=True)
        # The right password of a real user: a refusal is the client's, not a wrong credential's.
        srp = AWSSRP(username=email, password=secret, pool_id=pool, client_id=client_id, client=idp)
        refused["USER_SRP_AUTH"] = _refused(lambda: idp.initiate_auth(AuthFlow="USER_SRP_AUTH", AuthParameters=srp.get_auth_params(), ClientId=client_id))
        password_parameters = {"USERNAME": email, "PASSWORD": secret}
        refused["USER_PASSWORD_AUTH"] = _refused(
            lambda: idp.initiate_auth(AuthFlow="USER_PASSWORD_AUTH", AuthParameters=password_parameters, ClientId=client_id)
        )
        refused["ADMIN_USER_PASSWORD_AUTH"] = _refused(
            lambda: idp.admin_initiate_auth(UserPoolId=pool, ClientId=client_id, AuthFlow="ADMIN_USER_PASSWORD_AUTH", AuthParameters=password_parameters)
        )
    finally:
        support.insist(
            lambda: support.delete_users(idp, pool, [email]),
            "deleting this run's local user",
            by_hand=f"Delete it by hand: the user of the pool {pool} whose name begins with {MARKER}-.",
        )
        deployment["journal"].done("local_user")
    # Twin: the one flow the client allows works, with a federated person's refresh token.
    fresh = _refresh(deployment, _tokens(federated, "security_a")["refresh_token"])
    assert support.claims_of(fresh["IdToken"]).get(GROUPS_ATTRIBUTE) == federated["results"]["security_a"]["id"][GROUPS_ATTRIBUTE]
    deployment["report"]["password_flows"] = {**refused, "REFRESH_TOKEN_AUTH": "tokens"}


def test_a_federated_person_cannot_write_the_groups_attribute(deployment, federated):
    """Whether a person could raise their own role: the client may write the attribute, their tokens may not.

    Every access token a signed-in person can get is tried: the one the
    hosted sign-in gave, and those from a refresh through the SDK, which is
    the only flow the workforce client leaves open to them.
    """
    idp, pool = deployment["idp"], deployment["pool"]
    tokens = _tokens(federated, "developer")
    groups = federated["groups"]
    username = federated["results"]["developer"]["id"]["cognito:username"]
    before = federated["results"]["developer"]["id"][GROUPS_ATTRIBUTE]
    wanted = f"[{groups['security']['id']}, {groups['security']['name']}]"
    measured: dict = {}
    deployment["report"]["federated_write"] = measured
    try:
        candidates = [("hosted", tokens["access_token"]), ("refreshed", _refresh(deployment, tokens["refresh_token"])["AccessToken"])]
        if hasattr(idp, "get_tokens_from_refresh_token"):
            # The service's newer operation for the same exchange, where the installed SDK has it.
            newer = idp.get_tokens_from_refresh_token(RefreshToken=tokens["refresh_token"], ClientId=deployment["client_id"])
            candidates.append(("refreshed_by_get_tokens", newer["AuthenticationResult"]["AccessToken"]))
        for label, access in candidates:
            scope = support.claims_of(access).get("scope", "")
            measured[label] = {"scope": scope}
            measured[label]["update_refused_with"] = _refused(
                lambda access=access: idp.update_user_attributes(AccessToken=access, UserAttributes=[{"Name": GROUPS_ATTRIBUTE, "Value": wanted}])
            )
            # Reading one's own profile through the SDK needs the same scope. Recorded, not judged: it changes nothing.
            measured[label]["get_user"] = _outcome(lambda access=access: idp.get_user(AccessToken=access))
            assert ADMIN_SCOPE not in scope, f"the {label} access token carries {ADMIN_SCOPE}"
        # Twin: the token is a good one. The hosted endpoint for the user's own claims accepts it.
        request = urllib.request.Request(f"{deployment['hosted']}/oauth2/userInfo")
        request.add_header("Authorization", f"Bearer {tokens['access_token']}")
        request.add_header("User-Agent", support.USER_AGENT)
        with urllib.request.urlopen(request, timeout=30) as response:
            info = json.loads(response.read())
            assert response.status == 200 and info.get("email"), sorted(info)
        measured["user_info"] = 200
    finally:
        # Nothing changed. Should a write have gone through after all, the attribute is put back.
        stored = _attributes(idp, pool, username)
        measured["attribute_unchanged"] = stored.get(GROUPS_ATTRIBUTE) == before
        if not measured["attribute_unchanged"]:
            idp.admin_update_user_attributes(UserPoolId=pool, Username=username, UserAttributes=[{"Name": GROUPS_ATTRIBUTE, "Value": before}])
    assert measured["attribute_unchanged"], "a federated person changed their own groups; the attribute was put back"
    status, me = _me(_refresh(deployment, tokens["refresh_token"])["IdToken"])
    assert status == 200 and me["portal_role"] == "developer", me


def test_federated_responders_contain_and_release(deployment, federated, workload_session):
    if not CONTAIN:
        pytest.skip("PORTAL_FEDERATED_CONTAIN=1 is not set")
    runtime_arn = support.required("PORTAL_CONTAINMENT_RUNTIME_ARN")
    runtime_region, account, runtime_id = support.runtime_parts(runtime_arn)
    control = workload_session.client("bedrock-agentcore-control", region_name=runtime_region)
    assert workload_session.client("sts").get_caller_identity()["Account"] == account
    support.require_validation_runtime(control, runtime_arn)
    if support.is_contained(control, runtime_arn):
        raise RuntimeError("the validation Runtime is already contained; release it first")
    portal = support.Portal(API, os.environ.get("PORTAL_CONTAINMENT_AGENT_ID") or runtime_id, runtime_arn)
    token = {name: _tokens(federated, name)["id_token"] for name in ("security_a", "security_b", "developer")}
    nobody = federated["results"]["nogroup"]["tokens"]
    reason = "Live validation: federated responders contain and release."
    measured: dict = {}
    deployment["report"]["containment"] = measured
    journal = deployment["journal"]
    placed: list[str] = []
    unanswered = [False]

    def contain(person_token: str):
        """One contain request. Whether it placed a block is noted: only a block of this run is lifted afterwards."""
        unanswered[0] = True
        status, body = portal.contain(person_token, reason)
        if status == 200 and isinstance(body, dict) and body.get("changed") is True:
            placed.append(str(body.get("request_id")))
            journal.note("containment", request_id=body.get("request_id"), contained_at=round(time.time(), 3))
        if status is not None and status < 500:
            unanswered[0] = False
        return status, body

    by_hand = (
        f"By hand: release the agent in the portal as a second responder, or remove the statement {support.CONTAINMENT_SID} "
        f"from the resource policy of the Runtime {runtime_id} with the cell account's credentials."
    )
    # On record before the first request, also before those that must be refused.
    journal.intend("containment", "containment", runtime_arn=runtime_arn, agent_id=portal.agent_id)
    try:
        status, body = contain(token["developer"])
        assert status == 403, ("developer", status, body)
        if nobody:
            status, body = contain(nobody["id_token"])
            # Refused by the API (403) where it is reached directly, and by the gateway (401) behind
            # the distribution: a person the profile read refuses is never handed a caller key.
            assert status == support.refusal_without_a_role(API, token["security_a"]), ("nogroup", status, body)
        assert not support.is_contained(control, runtime_arn), "a refused contain changed the Runtime's policy"
        status, result = contain(token["security_a"])
        assert status == 200 and result["changed"] is True, result
        assert support.is_contained(control, runtime_arn)
        view = portal.view(token["security_b"])
        assert view["state"] == "contained" and view["contained_by_me"] is False, view
        assert portal.view(token["security_a"])["contained_by_me"] is True
        # The record names the person by the address the identity provider gave.
        measured["contained_by_label_is_the_persons_address"] = view.get("contained_by_label") == federated["results"]["security_a"]["id"].get("email")
        # The two-person rule holds for federated people as for local ones.
        status, body = portal.release(token["security_a"])
        assert status == 403 and "CON-03-N" in json.dumps(body), body
        status, body = portal.release(token["developer"])
        assert status == 403, body
        status, released = portal.release(token["security_b"])
        assert status == 200, released
        assert not support.is_contained(control, runtime_arn)
        measured["released_by_the_second_person"] = True
    finally:
        if placed or unanswered[0]:
            # A block of this run, or a request that was never answered. Repeated until it is lifted.
            measured["cleanup"] = support.insist(
                lambda: support.release_or_remove(portal, token["security_b"], control, runtime_arn),
                "releasing the validation Runtime",
                by_hand=by_hand,
            )
        else:
            # No request of this run placed a block. A Runtime that somebody else contained meanwhile stays contained.
            measured["cleanup"] = "not contained by this run"
        journal.done("containment")


def test_a_local_users_tokens_from_before_the_switch_are_worth_nothing(deployment):
    """Switching the SAML option on replaces the app client. Tokens of the old client must gain nothing by it."""
    if MODE != "saml" or not LOCAL_TOKENS:
        pytest.skip("PORTAL_FEDERATED=saml and PORTAL_FEDERATED_LOCAL_TOKENS are not set")
    idp = deployment["idp"]
    before = json.loads(Path(LOCAL_TOKENS).read_text())
    assert before["pool"] == deployment["pool"], "the tokens are of another user pool"
    assert before["client_id"] != deployment["client_id"], "the app client was not replaced by the switch"
    measured: dict = {"old_client_replaced": True}
    deployment["report"]["local_tokens_after_switch"] = measured
    try:
        expires_in = support.seconds_left(before["access_token"])
        if expires_in > 30:
            measured["update_refused_with"] = _refused(
                lambda: idp.update_user_attributes(
                    AccessToken=before["access_token"], UserAttributes=[{"Name": GROUPS_ATTRIBUTE, "Value": "[security-and-risk]"}]
                )
            )
        else:
            # An expired token is refused for being expired, which proves nothing about the switch.
            measured["update_refused_with"] = "not measured: the access token had expired"
        measured["refresh_refused_with"] = _refused(lambda: _refresh(deployment, before["refresh_token"], client_id=before["client_id"]))
        measured["refresh_on_new_client_refused_with"] = _refused(lambda: _refresh(deployment, before["refresh_token"]))
        stored = _attributes(idp, deployment["pool"], before["username"])
        assert GROUPS_ATTRIBUTE not in stored, stored
        # Twin, from the same file: before the switch this user's token wrote an attribute its client allowed.
        assert before["wrote_locale_before_the_switch"] is True and stored.get("locale") == "en", stored
    finally:
        if before["username"].startswith("portal-live-"):
            support.insist(
                lambda: support.delete_users(idp, deployment["pool"], [before["username"]]),
                "deleting the local user that was kept for this check",
                by_hand=f"Delete it by hand: the user of the pool {deployment['pool']} that {LOCAL_TOKENS} names.",
            )
            # The user is gone, and with it what its tokens were for: the file that held them goes too.
            Path(LOCAL_TOKENS).unlink(missing_ok=True)
    assert "not measured" not in measured["update_refused_with"], (
        "the kept access token had expired before this run; run the local mode again shortly before the switch"
    )
