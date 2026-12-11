# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""AWS Lambda entry point of the cost collector function (the scheduled read of billed cost).

Its schedule invokes it; it serves no route, and no request to the portal
reaches it. It runs under a role of its own, which is not the read API's,
and it is the only function of the portal that asks AWS Cost Explorer and
AWS Budgets anything. ``PORTAL_ACTION_ROLE`` must be ``cost-collector``.
It loads no web framework.
"""

from portal_api.cost.collector import lambda_handler
from portal_api.logging_setup import set_log_level

set_log_level()

handler = lambda_handler
