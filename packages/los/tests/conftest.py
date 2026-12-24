import pytest

from canonical.testing import clock, engine  # noqa: F401  (fixtures)


class _NoDispatch:
    def dispatch(self, requests):
        pass

    def dispatch_later(self, requests, delay_seconds):
        pass


class Api:
    """JSON test client: get/post return (status, json); the NBFC is sent on every call."""

    def __init__(self, client, tenant):
        self.client, self.tenant = client, tenant

    user = None  # signed-in user (X-Forwarded-User, sign-in mode "none"); None = the internal user

    def _headers(self):
        return {"X-Forwarded-User": self.user} if self.user else {}

    def get(self, path, **query):
        resp = self.client.get(f"/api{path}", query_string={"tenant": self.tenant, **query}, headers=self._headers())
        return resp.status_code, resp.get_json(silent=True)

    def post(self, path, **body):
        resp = self.client.post(f"/api{path}", json={"tenant": self.tenant, **body}, headers=self._headers())
        return resp.status_code, resp.get_json(silent=True)

    def as_user(self, user):
        self.user = user
        return self


@pytest.fixture
def make_api(engine, tmp_path):  # noqa: F811
    """make_api(with_los=True) -> Api for NBFC nbfc_001; with_los=False = a release package without the module."""
    from app.api import ApiServices, create_app
    from app.api.auth import Groups, identity_provider
    from app.ports.files import LocalFileStore

    def make(with_los: bool = True) -> Api:
        services = ApiServices.build(engine, LocalFileStore(tmp_path), _NoDispatch(), None, tenant=None)
        app = create_app(services, identity_provider("none", None, Groups(None, None, True)))
        app.config.update(TESTING=True)
        if with_los:
            import los

            los.register(app)
        return Api(app.test_client(), "nbfc_001")

    return make
