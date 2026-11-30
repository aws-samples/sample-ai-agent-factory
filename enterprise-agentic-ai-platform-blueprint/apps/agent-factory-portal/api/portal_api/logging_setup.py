# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""The log level of a function, set where the function starts. Standard library only.

``PORTAL_LOG_LEVEL`` sets the level of the portal's own log lines. The
loggers of the AWS SDK are never set below ``INFO``, whatever it says: at
``DEBUG`` the SDK writes whole requests and responses to the log, and among
them are the temporary credentials of a role a function assumed, a secret
the gateway authorizer read, and the token of a pipeline approval that
waits. None of those is for a log group.
"""

from __future__ import annotations

import logging
import os

# The AWS SDK, and the HTTP client under it.
SDK_LOGGERS = ("botocore", "boto3", "s3transfer", "urllib3")


def set_log_level() -> None:
    """Set the root logger to ``PORTAL_LOG_LEVEL`` (default ``INFO``), and keep the SDK's loggers at ``INFO`` or above.

    A value that is no log level raises, as it always did: a function with
    such a setting does not start.
    """
    root = logging.getLogger()
    root.setLevel(os.environ.get("PORTAL_LOG_LEVEL", "INFO"))
    # Below INFO the SDK's loggers are given a level of their own. Otherwise they follow the root.
    level = logging.INFO if root.level < logging.INFO else logging.NOTSET
    for name in SDK_LOGGERS:
        logging.getLogger(name).setLevel(level)
