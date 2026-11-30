# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""AWS Lambda entry point of the sweeper function (background sweeps of a contained Runtime).

It is invoked by its queue, serves no route, and runs under a role of its
own, which is not the containment function's. ``PORTAL_ACTION_ROLE`` must be
``sweeper``.
"""

from portal_api.actions.sweeper import lambda_handler
from portal_api.logging_setup import set_log_level

set_log_level()

handler = lambda_handler
