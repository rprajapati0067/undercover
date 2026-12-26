import json
from types import SimpleNamespace
from typing import cast

import pytest
from mangum.types import LambdaContext
from sqlalchemy.pool import NullPool
from starlette.routing import Mount

from backend import db
from backend.main import Dashboard, app, handler

INDEX = "<!doctype html><title>UnderCover</title>"
SCRIPT = "console.log('dashboard')"


def event(path: str, method: str = "GET") -> dict:
    """A request as a Lambda Function URL sends it to the function."""
    host = "example.lambda-url.us-east-1.on.aws"
    return {
        "version": "2.0",
        "routeKey": "$default",
        "rawPath": path,
        "rawQueryString": "",
        "headers": {"host": host, "x-forwarded-proto": "https"},
        "requestContext": {
            "accountId": "anonymous",
            "apiId": "example",
            "domainName": host,
            "domainPrefix": "example",
            "http": {
                "method": method,
                "path": path,
                "protocol": "HTTP/1.1",
                "sourceIp": "203.0.113.1",
                "userAgent": "test",
            },
            "requestId": "test",
            "routeKey": "$default",
            "stage": "$default",
            "time": "26/Dec/2026:12:00:00 +0000",
            "timeEpoch": 1798286400000,
        },
        "isBase64Encoded": False,
    }


def call(path: str, method: str = "GET") -> dict:
    """Send a request through the Lambda handler."""
    return handler(event(path, method), cast(LambdaContext, SimpleNamespace()))


@pytest.fixture
def build(tmp_path, monkeypatch):
    """Point the backend at a stand-in for the dashboard's build."""
    (tmp_path / "index.html").write_text(INDEX)
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "app.js").write_text(SCRIPT)
    [dashboard] = [r.app for r in app.routes if isinstance(r, Mount)]
    assert isinstance(dashboard, Dashboard)
    monkeypatch.setattr(dashboard, "all_directories", [tmp_path])
    return tmp_path


def test_the_lambda_handler_answers_a_function_url_request():
    response = call("/api/health")
    assert response["statusCode"] == 200
    assert json.loads(response["body"]) == {"status": "ok"}


def test_the_lambda_handler_serves_the_dashboard(build):
    for path in ("/", "/improvement", "/claims/CLM-1001"):  # a refresh on any page
        response = call(path)
        assert (response["statusCode"], response["body"]) == (200, INDEX)
    assert call("/assets/app.js")["body"] == SCRIPT


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_an_unknown_api_path_still_gets_a_json_404(build, method):
    response = call("/api/nothing-here", method)
    assert response["statusCode"] == 404
    assert json.loads(response["body"]) == {"detail": "Not Found"}


def test_without_a_build_the_backend_runs_as_before(build, monkeypatch):
    [dashboard] = [r.app for r in app.routes if isinstance(r, Mount)]
    monkeypatch.setattr(dashboard, "all_directories", [build / "missing"])
    response = call("/")
    assert response["statusCode"] == 404
    assert json.loads(response["body"]) == {"detail": "Not Found"}
    assert call("/api/health")["statusCode"] == 200


def test_on_lambda_each_request_opens_its_own_connection(monkeypatch):
    made = []
    real = db.create_engine

    def create_engine(url, **options):
        made.append(options)
        return real(url, **options)

    monkeypatch.setattr(db, "create_engine", create_engine)
    monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", "undercover-app")
    db.engine_for.cache_clear()
    try:
        engine = db.engine_for("postgresql+psycopg://user:secret@pooler.test:6543/db")
    finally:
        db.engine_for.cache_clear()
    assert isinstance(engine.pool, NullPool)  # nothing kept between requests
    assert made[0]["connect_args"]["prepare_threshold"] is None
