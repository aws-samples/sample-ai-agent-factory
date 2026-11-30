# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""AWS Lambda entry point of the proposer function (API Gateway HTTP API, payload v2).

Serves only the two proposer routes and only when PORTAL_ACTION_ROLE is
"proposer": a change is proposed for a Workstream, and taken back by the
person who proposed it. It runs under a role of its own, which can record a
proposal and cannot record a decision on one. It changes nothing that is
deployed.
"""

from mangum import Mangum

from portal_api.actions.app import create_action_app

app = create_action_app("proposer")
handler = Mangum(app, lifespan="off")
