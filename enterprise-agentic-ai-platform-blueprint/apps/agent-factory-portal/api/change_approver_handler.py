# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""AWS Lambda entry point of the change approver function (API Gateway HTTP API, payload v2).

Serves only the two decision routes and only when PORTAL_ACTION_ROLE is
"change-approver": a second person approves or rejects a proposed change, and
an approval yields its change descriptor. It runs under a role of its own,
which can record a decision and cannot record a proposal. It holds no
credential of any repository and changes nothing that is deployed.
"""

from mangum import Mangum

from portal_api.actions.app import create_action_app

app = create_action_app("change-approver")
handler = Mangum(app, lifespan="off")
