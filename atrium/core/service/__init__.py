"""The service layer — the write function, reads and the action catalog (ADR-003 · REQ-005).

Console, skins, MCP and CLI reach company data only through `Service`.
"""

from atrium.core.service.bootstrap import BootstrapError, BootstrapMember, bootstrap_members
from atrium.core.service.catalog import CatalogEntry, build_catalog
from atrium.core.service.errors import RejectCode, Rejected
from atrium.core.service.service import Applied, Service

__all__ = [
    "Applied",
    "BootstrapError",
    "BootstrapMember",
    "CatalogEntry",
    "RejectCode",
    "Rejected",
    "Service",
    "bootstrap_members",
    "build_catalog",
]
