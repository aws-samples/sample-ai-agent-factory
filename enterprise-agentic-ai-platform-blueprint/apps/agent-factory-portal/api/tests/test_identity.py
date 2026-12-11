# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
from __future__ import annotations

import pytest

from portal_api.identity.provider import (
    CognitoProvider,
    EntraProvider,
    NotAuthenticated,
    NotAuthorized,
    console_role,
    parse_multi_value,
    parse_saml_groups,
    resolve_role,
)

ROLE_MAP = {
    "platform-admins": "platform",
    "sec": "security",
    "sre-oncall": "sre",
    "finance": "finops",
    "approvers": "approver",
    "devs": "developer",
    "viewers": "readonly",
    "Portal.Admin": "platform",
}


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("[devs viewers]", ("devs", "viewers")),
        ('["devs","viewers"]', ("devs", "viewers")),
        ("[devs, viewers]", ("devs", "viewers")),
        (["devs", "viewers", "devs"], ("devs", "viewers")),
        ("devs", ("devs",)),
        ("[]", ()),
        ("", ()),
        (None, ()),
        (42, ()),
        ([1, "devs", None], ("devs",)),
    ],
)
def test_parse_multi_value(raw, expected):
    assert parse_multi_value(raw) == expected


def test_highest_privilege_role_wins():
    assert resolve_role(["viewers", "devs"], ROLE_MAP) == "developer"
    assert resolve_role(["devs", "sec", "finance"], ROLE_MAP) == "security"
    assert resolve_role(["viewers", "platform-admins", "sec"], ROLE_MAP) == "platform"
    assert resolve_role(["approvers", "finance"], ROLE_MAP) == "approver"
    assert resolve_role(["sre-oncall", "approvers"], ROLE_MAP) == "sre"


def test_unmapped_groups_have_no_role():
    assert resolve_role(["strangers"], ROLE_MAP) is None
    assert resolve_role([], ROLE_MAP) is None


def test_cognito_principal_from_bracketed_groups():
    claims = {"sub": "sub-1", "email": "a@example.com", "cognito:username": "alice", "cognito:groups": "[devs sec]"}
    principal = CognitoProvider().principal(claims, ROLE_MAP)
    assert principal.subject == "sub-1"
    assert principal.email == "a@example.com"
    assert principal.display_name == "a@example.com"
    assert principal.groups == ("devs", "sec")
    assert principal.role == "security"


def test_cognito_principal_from_json_array_groups():
    claims = {"sub": "sub-1", "cognito:groups": '["viewers"]'}
    principal = CognitoProvider().principal(claims, ROLE_MAP)
    assert principal.role == "readonly"
    assert principal.email is None


@pytest.mark.parametrize(
    ("custom", "expected_groups", "role"),
    [
        # As Amazon Cognito writes several values: bracketed, comma-delimited, each value form-encoded.
        ("[devs, sec]", ("viewers", "devs", "sec"), "security"),
        ("[devs,platform-admins]", ("viewers", "devs", "platform-admins"), "platform"),
        ("[devs, viewers, devs]", ("viewers", "devs"), "developer"),
        ("[Portal.Admin]", ("viewers", "Portal.Admin"), "platform"),
        # A single value is one group, as it is.
        ("devs", ("viewers", "devs"), "developer"),
        ("", ("viewers",), "readonly"),
        ("[]", ("viewers",), "readonly"),
    ],
)
def test_cognito_unions_saml_custom_groups(custom, expected_groups, role):
    claims = {"sub": "sub-1", "identities": "[x]", "cognito:groups": "[viewers]", "custom:groups": custom}
    principal = CognitoProvider().principal(claims, ROLE_MAP)
    assert principal.groups == expected_groups
    assert principal.role == role


def test_cognito_saml_user_with_only_custom_groups():
    federated = {"sub": "sub-1", "identities": "[x]"}
    principal = CognitoProvider().principal({**federated, "custom:groups": "[sec, strangers]"}, ROLE_MAP)
    assert principal.role == "security"
    with pytest.raises(NotAuthorized):
        CognitoProvider().principal({**federated, "custom:groups": "strangers"}, ROLE_MAP)


def test_cognito_ignores_custom_groups_on_a_local_users_token():
    """CDK-ID-1: only a federated token (identities claim) may carry groups in custom:groups."""
    local = {"sub": "sub-1", "cognito:groups": "[viewers]", "custom:groups": "[sec]"}
    assert CognitoProvider().principal(local, ROLE_MAP).role == "readonly"
    with pytest.raises(NotAuthorized):
        CognitoProvider().principal({"sub": "sub-1", "custom:groups": "[sec]"}, ROLE_MAP)
    assert CognitoProvider().principal({**local, "identities": "[x]"}, ROLE_MAP).role == "security"


# --- CDK-ID-2: custom:groups is read exactly as Amazon Cognito writes a multi-valued SAML attribute ----


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        # The documented form: comma-delimited in square brackets, values URL form-encoded.
        ("[Platform+Admins, Dev+Team]", ("Platform Admins", "Dev Team")),
        ("[Platform+Admins,Dev+Team]", ("Platform Admins", "Dev Team")),
        ("[Research%2C+EU, Ops%2FSRE]", ("Research, EU", "Ops/SRE")),
        ("[a1b2c3d4-0000, e5f6.g7_h8*]", ("a1b2c3d4-0000", "e5f6.g7_h8*")),
        ("[C%2B%2B+Guild]", ("C++ Guild",)),
        # A space never separates, encoded or not: one name stays one name.
        ("[Platform Admins, Dev Team]", ("Platform Admins", "Dev Team")),
        ("[Dev Admins]", ("Dev Admins",)),
        ("[devs sec]", ("devs sec",)),
        # A single value is not flattened: it is one group, neither split nor decoded.
        ("Platform Admins", ("Platform Admins",)),
        ("devs,sec", ("devs,sec",)),
        ("A+B", ("A+B",)),
        # Never a JSON array: the quotes stay, so nothing maps.
        ('["devs","sec"]', ('"devs"', '"sec"')),
        ("[]", ()),
        ("[ , ]", ()),
        ("", ()),
        (None, ()),
        (42, ()),
        (["Platform Admins", "devs", 7, "devs"], ("Platform Admins", "devs")),
    ],
)
def test_saml_groups_are_split_on_commas_and_form_decoded(raw, expected):
    assert parse_saml_groups(raw) == expected


def test_a_word_of_a_group_name_does_not_stand_for_another_group():
    """The defect: ``[Dev Admins]`` was split on the space, and ``Admins`` mapped to platform."""
    role_map = {"Admins": "platform", "Platform Admins": "platform", "Dev Team": "developer", "Dev": "security"}
    for raw in ("[Dev Admins]", "[Dev+Admins]", "[Dev+Admins, Team+Admins]", "Dev Admins", "Dev,Admins"):
        with pytest.raises(NotAuthorized):
            CognitoProvider().principal({"sub": "s", "identities": "[x]", "custom:groups": raw}, role_map)
    # The twin: the same names, each a whole group, map.
    for raw, role in (
        ("[Platform+Admins, Dev+Team]", "platform"),
        ("[Dev+Team]", "developer"),
        ("[Dev+Admins, Admins]", "platform"),
        ("Dev Team", "developer"),
    ):
        principal = CognitoProvider().principal({"sub": "s", "identities": "[x]", "custom:groups": raw}, role_map)
        assert principal.role == role, raw


def test_cognito_groups_keeps_its_own_forms():
    """``cognito:groups`` is still read as a list, a JSON array or a bracketed, space-separated string."""
    for raw in ("[devs sec]", '["devs","sec"]', ["devs", "sec"]):
        assert CognitoProvider().principal({"sub": "s", "cognito:groups": raw}, ROLE_MAP).groups == ("devs", "sec")


def test_entra_principal_uses_roles_and_groups():
    claims = {
        "oid": "oid-1",
        "sub": "ignored",
        "preferred_username": "bob@example.com",
        "name": "Bob",
        "roles": ["Portal.Admin"],
        "groups": "[viewers]",
    }
    principal = EntraProvider().principal(claims, ROLE_MAP)
    assert principal.subject == "oid-1"
    assert principal.email == "bob@example.com"
    assert principal.display_name == "Bob"
    assert principal.groups == ("Portal.Admin", "viewers")
    assert principal.role == "platform"


def test_entra_does_not_read_cognito_groups():
    with pytest.raises(NotAuthorized):
        EntraProvider().principal({"oid": "oid-1", "cognito:groups": ["platform-admins"]}, ROLE_MAP)


@pytest.mark.parametrize("provider", [CognitoProvider(), EntraProvider()])
def test_absent_claims_are_unauthenticated(provider):
    with pytest.raises(NotAuthenticated):
        provider.principal(None, ROLE_MAP)
    with pytest.raises(NotAuthenticated):
        provider.principal({}, ROLE_MAP)


def test_missing_subject_is_unauthenticated():
    with pytest.raises(NotAuthenticated):
        CognitoProvider().principal({"cognito:groups": ["devs"]}, ROLE_MAP)
    with pytest.raises(NotAuthenticated):
        EntraProvider().principal({"sub": "only-sub", "roles": ["Portal.Admin"]}, ROLE_MAP)


def test_no_mapped_group_is_forbidden():
    with pytest.raises(NotAuthorized):
        CognitoProvider().principal({"sub": "sub-1", "cognito:groups": ["strangers"]}, ROLE_MAP)
    with pytest.raises(NotAuthorized):
        CognitoProvider().principal({"sub": "sub-1"}, ROLE_MAP)


def test_console_role_levels():
    assert console_role("platform") == ("admin", 2)
    assert console_role("security") == ("operator", 1)
    assert console_role("sre") == ("operator", 1)
    assert console_role("approver") == ("operator", 1)
    assert console_role("finops") == ("viewer", 0)
    assert console_role("developer") == ("viewer", 0)
    assert console_role("readonly") == ("viewer", 0)


@pytest.mark.parametrize(
    ("claims", "expected"),
    [
        ({"name": "Ana", "email": "a@example.com", "cognito:username": "ana1", "preferred_username": "ana"}, "Ana"),
        ({"email": "a@example.com", "cognito:username": "ana1", "preferred_username": "ana"}, "a@example.com"),
        ({"cognito:username": "ana1", "preferred_username": "ana"}, "ana1"),
        ({"preferred_username": "ana"}, "ana"),
        ({}, "sub-1"),
    ],
)
def test_the_name_shown_to_the_caller(claims, expected):
    """``name`` is for display to the caller: the name, else the email, else a user name, else the subject."""
    principal = CognitoProvider().principal({"sub": "sub-1", "cognito:groups": "[devs]", **claims}, ROLE_MAP)
    assert principal.name == expected
    entra = EntraProvider().principal({"oid": "sub-1", "roles": ["Portal.Admin"], **claims}, ROLE_MAP)
    assert entra.name == expected


FEDERATED = '[{"userId":"u-1","providerName":"Corp","providerType":"SAML","primary":"true"}]'


@pytest.mark.parametrize(
    ("claims", "expected"),
    [
        # A local user: only an email that Cognito has verified. A boolean in a verified token,
        # the string API Gateway passes, in either case.
        ({"email": "a@example.com", "email_verified": True}, "a@example.com"),
        ({"email": "a@example.com", "email_verified": "true"}, "a@example.com"),
        ({"email": "a@example.com", "email_verified": "True"}, "a@example.com"),
        # An unverified email is whatever its owner typed: the subject is recorded instead.
        ({"email": "a@example.com", "email_verified": False}, "sub-1"),
        ({"email": "a@example.com", "email_verified": "false"}, "sub-1"),
        ({"email": "a@example.com"}, "sub-1"),
        ({"email": "a@example.com", "email_verified": "yes"}, "sub-1"),
        ({"email": "a@example.com", "email_verified": 1}, "sub-1"),
        # A federated user (the token has an identities claim): the email the identity provider set.
        (
            {"email": "a@corp.example", "email_verified": False, "identities": [{"providerName": "Corp"}]},
            "a@corp.example",
        ),
        ({"email": "a@corp.example", "identities": FEDERATED}, "a@corp.example"),
        ({"email": "a@example.com", "identities": []}, "sub-1"),
        ({"email": "a@example.com", "identities": "[]"}, "sub-1"),
        ({"email": "a@example.com", "identities": ""}, "sub-1"),
        ({"identities": FEDERATED}, "sub-1"),  # federated, but the token holds no email
        # A name is never what a person is recorded as: its owner can change it.
        ({"name": "Ana Admin", "cognito:username": "ana1", "preferred_username": "ana"}, "sub-1"),
        ({"name": "root@example.com", "email": "a@example.com", "email_verified": True}, "a@example.com"),
        ({}, "sub-1"),
    ],
)
def test_what_a_cognito_caller_is_recorded_as(claims, expected):
    principal = CognitoProvider().principal({"sub": "sub-1", "cognito:groups": "[devs]", **claims}, ROLE_MAP)
    assert principal.label == expected


@pytest.mark.parametrize(
    ("claims", "expected"),
    [
        # The directory assigns the user name; the person cannot edit it. No proof of a verified domain is asked.
        ({"preferred_username": "ana@corp.example", "upn": "ana.upn@corp.example", "name": "Ana"}, "ana@corp.example"),
        ({"upn": "ana.upn@corp.example", "name": "Ana", "email": "typed@example.com"}, "ana.upn@corp.example"),
        ({"preferred_username": "ana@corp.example", "xms_edov": False}, "ana@corp.example"),
        # An email claim alone is not used: it can be an address its owner set.
        ({"email": "typed@example.com", "name": "Ana"}, "oid-1"),
        ({"name": "Ana Admin"}, "oid-1"),
        ({}, "oid-1"),
    ],
)
def test_what_an_entra_caller_is_recorded_as(claims, expected):
    principal = EntraProvider().principal({"oid": "oid-1", "roles": ["Portal.Admin"], **claims}, ROLE_MAP)
    assert principal.label == expected


def test_a_principal_made_without_such_an_identifier_is_recorded_by_its_subject():
    from portal_api.identity.provider import Principal

    principal = Principal(
        subject="s-1", email="typed@example.com", display_name="Any Name", groups=(), role="developer"
    )
    assert (principal.label, principal.name) == ("s-1", "Any Name")
