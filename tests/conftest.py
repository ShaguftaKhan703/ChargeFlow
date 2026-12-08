"""Legacy API regressions use an explicit trusted test-service credential.

Authentication tests intentionally receive no injected credentials. The key
exists only in the disposable runner or a configured local test environment.
"""
import os

import httpx
import pytest


@pytest.fixture(autouse=True)
def trusted_regression_client(request, monkeypatch):
    if request.node.path.name == "test_authentication.py":
        return
    key = os.getenv("CHARGEFLOW_TEST_SERVICE_KEY")
    if not key:
        return
    original = httpx.Client.__init__

    def initialize(self, *args, **kwargs):
        headers = dict(kwargs.pop("headers", {}) or {})
        headers.setdefault("X-Service-Key", key)
        kwargs["headers"] = headers
        original(self, *args, **kwargs)

    monkeypatch.setattr(httpx.Client, "__init__", initialize)
