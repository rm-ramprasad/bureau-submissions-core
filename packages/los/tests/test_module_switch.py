"""L1-1 (#197): the LOS module is installed only in its release package and on only when the NBFC switches it on."""

from __future__ import annotations

from sqlalchemy import select

from app.audit import audit_event
from app.configstore import settings as client_settings
from app.configstore import store


def _modules(api):
    return api.get("/admin/settings")[1]["modules"]


def test_off_until_the_admin_switches_it_on(make_api, engine):
    api = make_api()
    assert _modules(api) == [{"module": "LOS", "label": "Loan origination (LOS)", "enabled": False}]
    assert api.get("/los/status")[0] == 404
    assert api.get("/me")[1]["modules"] == []

    status, err = api.post("/admin/modules/los", enabled=True)
    assert status == 400 and "reason" in err["error"]
    status, out = api.post("/admin/modules/los", enabled=True, reason="credit team pilot")
    assert status == 200 and out["message"] == "Loan origination (LOS): on."
    assert client_settings.enabled_modules(engine, "nbfc_001") == ["LOS"]
    assert _modules(api)[0]["enabled"] and api.get("/me")[1]["modules"] == ["LOS"]
    assert api.get("/los/status") == (200, {"module": "LOS", "enabled": True})
    assert api.post("/admin/modules/LOS", enabled=True, reason="again")[1]["message"] == "Nothing changed."

    assert api.post("/admin/modules/LOS", enabled=False, reason="pause")[0] == 200
    assert client_settings.enabled_modules(engine, "nbfc_001") == []
    assert api.get("/los/status")[0] == 404

    with engine.connect() as conn:
        actions = list(conn.execute(select(audit_event.c.action)).scalars())
    assert actions.count("MODULES_CHANGED") == 2
    assert store.versions(engine, "nbfc_001")[0].action == "MODULES_CHANGED"


def test_on_for_one_nbfc_only(make_api, engine):
    from datetime import datetime

    from canonical.tenants import Tenant, TenantRepository

    TenantRepository(engine, clock=lambda: datetime(2026, 10, 1)).upsert(Tenant("nbfc_002", "Two", "nbfc_002"))
    api = make_api()
    api.post("/admin/modules/LOS", enabled=True, reason="pilot")
    other = make_api()
    other.tenant = "nbfc_002"
    assert other.get("/los/status")[0] == 404 and other.get("/me")[1]["modules"] == []


def test_a_package_without_the_module_offers_nothing(make_api, engine):
    api = make_api(with_los=False)
    assert _modules(api) == [] and api.get("/los/status")[0] == 404
    assert api.post("/admin/modules/LOS", enabled=True, reason="r")[0] == 404
    client_settings.put(engine, "nbfc_001", "modules", ["LOS"], "test")  # switched on, then a package without it
    assert api.get("/me")[1]["modules"] == []


def test_bad_requests(make_api):
    api = make_api()
    assert api.post("/admin/modules/LOS", enabled="yes", reason="r")[0] == 400
    assert api.post("/admin/modules/LOS", enabled=True, reason="r", tenant="")[0] == 400


def test_module_names_are_checked():
    import pytest

    assert client_settings.check_modules(["los", "LOS "]) == ["LOS"]
    for bad in ("LOS", [1], [""]):
        with pytest.raises(ValueError, match="list of module names"):
            client_settings.check_modules(bad)
    with pytest.raises(ValueError, match="not in this release: XYZ"):
        client_settings.check_modules(["xyz"], known={"LOS"})
