"""Optional modules (ADR 0004 optional:<module>, ADR 0005): a module is INSTALLED when its package is in the release
package and registered itself at start-up (los.register), and ENABLED when the client switched it on (Admin page,
Modules; client setting "modules"). A module's routes and menu items need both.

This module knows modules only by name: app never imports a module's package.
"""

from __future__ import annotations

from flask import Flask, current_app
from sqlalchemy import Engine

from app.api.common import selected_tenant
from app.configstore import settings as client_settings

EXTENSION = "bureau_modules"


def installed(app: Flask | None = None) -> dict[str, str]:
    """Installed modules of this app: name -> label (a module adds itself in its register(app))."""
    found: dict[str, str] = (app or current_app).extensions.setdefault(EXTENSION, {})
    return found


def enabled(engine: Engine, tenant_id: str | None) -> list[str]:
    """The installed modules this NBFC switched on (none without an NBFC)."""
    if not tenant_id:
        return []
    return [m for m in client_settings.enabled_modules(engine, tenant_id) if m in installed()]


def enabled_for_request(engine: Engine) -> list[str]:
    """The modules on for the caller: the deployment's NBFC, or the `tenant` argument (tests, several NBFCs)."""
    return enabled(engine, selected_tenant())
