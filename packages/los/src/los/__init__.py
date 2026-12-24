"""The LOS module (ADR 0005): credit makers propose sanctions and changes, credit checkers approve them; the core
write service (canonical.master.changes) writes only what is approved.

An optional module (ADR 0004): app and the layers below never import it. The shell calls register(app) when the
package is installed (only the release package of a client with modules ["los"] has it); each route then also needs
the client's setting (Admin page, Modules) switched on, or it answers 404.
"""

from __future__ import annotations

from flask import Flask

MODULE = "LOS"
LABEL = "Loan origination (LOS)"


def register(app: Flask) -> None:
    """Add the module's routes under /api/los and make it known to the app (Admin page, /api/me)."""
    from app.api.modules import installed
    from los.api import bp

    installed(app)[MODULE] = LABEL
    app.register_blueprint(bp, url_prefix="/api/los")
