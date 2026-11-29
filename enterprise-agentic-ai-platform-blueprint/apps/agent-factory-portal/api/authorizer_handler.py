# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""AWS Lambda entry point of the portal's gateway authorizer (HTTP API, payload format 2.0, simple responses).

Amazon API Gateway invokes it before a route's budget is counted and before
a function runs. It serves no route and decides nothing about roles. It
loads no web framework.

The origin secret and the issuer's keys are read here, when the execution
environment starts, so the first caller does not wait for them and a
passing failure of either does not become that caller's answer.
"""

import logging
import os

from portal_api.identity import gateway_authorizer

logging.getLogger().setLevel(os.environ.get("PORTAL_LOG_LEVEL", "INFO"))

gateway_authorizer.warm()
handler = gateway_authorizer.lambda_handler
