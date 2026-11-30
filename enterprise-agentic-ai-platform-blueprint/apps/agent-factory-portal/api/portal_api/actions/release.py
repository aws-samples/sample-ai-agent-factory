# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""The one write of the release approval function: the answer to a pipeline's production approval.

Made with the function's own role, in the Platform account, where the
Workload pipelines are. The role may answer the production approval of the
pipelines the cells name and no other approval: IAM holds it to
``<pipeline>/Prod/ProdGatewayApproval`` and ``<pipeline>/Prod/ProdApproval``.
The function reads the state of a pipeline through
``portal_api/aws/pipeline_state.py`` and writes nothing else to it.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from botocore.config import Config
from botocore.exceptions import ClientError

from portal_api.aws.session import BOTO_CONFIG

# The answer is sent once and never sent again by the SDK. An answer that was taken while its
# reply was lost would otherwise be sent a second time, be refused as "already answered", and be
# recorded as a decision somebody else took. Sent once, a lost reply is what it is: not known.
APPROVAL_CONFIG = BOTO_CONFIG.merge(Config(retries={"total_max_attempts": 1, "mode": "standard"}))

# With these the pipeline says that the approval is no longer open: it was answered, or it expired.
ANSWERED_CODES = frozenset({"InvalidApprovalTokenException", "ApprovalAlreadyCompletedException"})
# With these it says that the approval the configuration names is not there (any more).
NOT_THERE_CODES = frozenset({"PipelineNotFoundException", "StageNotFoundException", "ActionNotFoundException"})


def put_approval_result(
    client: Any, pipeline_name: str, stage: str, action: str, token: str, status: str, summary: str
) -> dt.datetime | None:
    """Hand the pipeline the answer to one approval request. Returns when the pipeline service took it.

    ``token`` names the one approval request the answer is for, as the
    state of the pipeline gave it in this same request: an answer can
    therefore never reach an approval that began to wait afterwards.
    """
    response = client.put_approval_result(
        pipelineName=pipeline_name,
        stageName=stage,
        actionName=action,
        result={"status": status, "summary": summary},
        token=token,
    )
    approved_at = response.get("approvedAt")
    return approved_at if isinstance(approved_at, dt.datetime) else None


def may_have_been_applied(exc: BaseException) -> bool:
    """Whether an answer that failed this way may have reached the pipeline all the same.

    The answer is sent once (``APPROVAL_CONFIG``). A refusal, which is any
    reply below 500 and so also "too many requests", was not applied. A
    server error leaves it open, and so does every failure with no reply at
    all (a timeout, a connection that broke).
    """
    if not isinstance(exc, ClientError):
        return True
    status = (exc.response.get("ResponseMetadata") or {}).get("HTTPStatusCode")
    return not isinstance(status, int) or status >= 500
