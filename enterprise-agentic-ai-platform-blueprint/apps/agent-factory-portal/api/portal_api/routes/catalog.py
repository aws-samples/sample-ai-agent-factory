# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Model and tool catalogues, and the golden-path catalog."""

from __future__ import annotations

from fastapi import APIRouter

from portal_api.deps import CurrentPrincipal, Service
from portal_api.models.portal import CatalogModel, CatalogTool, GoldenPathCatalog

router = APIRouter(prefix="/catalog", tags=["catalog"])


@router.get("/models", response_model=list[CatalogModel])
def models(_: CurrentPrincipal, service: Service) -> list[CatalogModel]:
    return service.catalog_models()


@router.get("/tools", response_model=list[CatalogTool])
def tools(_: CurrentPrincipal, service: Service) -> list[CatalogTool]:
    return service.catalog_tools()


@router.get("/golden-paths", response_model=GoldenPathCatalog)
def golden_paths(_: CurrentPrincipal, service: Service) -> GoldenPathCatalog:
    """The golden paths with a support status per version, and how the caller's agents spread over them.

    The paths and versions are the same for every caller. The adoption counts are those of the
    caller's read scope, which ``read_scope`` in the answer states.
    """
    return service.catalog_golden_paths()
