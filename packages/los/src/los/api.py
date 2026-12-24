"""The LOS module's routes (/api/los/...). Every route answers 404 unless the client switched the module on."""

from __future__ import annotations

from collections.abc import Callable
from functools import wraps
from typing import Any

from flask import Blueprint, jsonify

from app.api.common import fail, svc
from app.api.modules import enabled_for_request
from los import MODULE

bp = Blueprint("los", __name__)


def module_on[F: Callable[..., Any]](view: F) -> F:
    """404 unless the module is switched on for the caller's NBFC (Admin page, Modules)."""

    @wraps(view)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        if MODULE not in enabled_for_request(svc().engine):
            fail("Not found", 404)
        return view(*args, **kwargs)

    return wrapper  # type: ignore[return-value]


@bp.get("/status")
@module_on
def status() -> Any:
    """The module is on (the pages use it to check before showing LOS actions)."""
    return jsonify(module=MODULE, enabled=True)
