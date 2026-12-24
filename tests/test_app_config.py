import json
import os
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.main import app

SCRIPT = """
import json
from fastapi.testclient import TestClient
from app.main import app
client = TestClient(app)
paths = ("/docs", "/redoc", "/openapi.json")
print(json.dumps([client.get(path).status_code for path in paths]))
"""


@pytest.mark.parametrize("enabled, status", [("false", 404), ("true", 200)])
def test_docs_follow_setting(enabled, status):
    # En otro proceso: las rutas se deciden al importar la aplicación.
    result = subprocess.run(
        [sys.executable, "-c", SCRIPT],
        env={**os.environ, "ENABLE_DOCS": enabled},
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(result.stdout) == [status] * 3


def preflight(origin, method="POST"):
    return TestClient(app).options(
        "/api/v1/ai/extract-expense-from-image",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": method,
            "Access-Control-Request-Headers": "authorization",
        },
    )


def test_cors_allows_what_the_frontend_uses():
    origin = settings.CORS_ORIGINS[0]
    response = preflight(origin)
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == origin
    assert "access-control-allow-credentials" not in response.headers


def test_cors_rejects_other_origins_and_methods():
    assert "access-control-allow-origin" not in preflight("https://evil.example").headers
    assert preflight(settings.CORS_ORIGINS[0], "DELETE").status_code == 400
