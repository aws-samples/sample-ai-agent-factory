# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""AWS Lambda entry point of the release approval function (API Gateway HTTP API, payload v2).

Serves only the two release decision routes and only when PORTAL_ACTION_ROLE is
"release-approver". It runs under a role of its own, which can answer the
production approval of the pipelines the cells name and no other approval.
"""

from mangum import Mangum

from portal_api.actions.app import create_action_app

app = create_action_app("release-approver")
handler = Mangum(app, lifespan="off")
