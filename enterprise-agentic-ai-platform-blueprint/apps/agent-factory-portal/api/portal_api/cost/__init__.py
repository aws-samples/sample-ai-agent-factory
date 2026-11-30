# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Billed cost: what a scheduled collector stores, and how the read API shows it.

``collector`` and ``snapshot_writer`` are the collector function's own code.
The read API imports neither: it reads the snapshot (``portal_api.aws.cost_store``)
and builds its answers from it (``view``), so no request can cause a call to
AWS Cost Explorer or AWS Budgets.
"""
