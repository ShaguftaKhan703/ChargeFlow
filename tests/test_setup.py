"""Offline safety checks for shared setup helpers."""

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("setup_helpers", ROOT / "scripts/dev.py")
setup = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(setup)


def test_sql_includes_are_resolved_inside_database():
    sql = setup.expand_sql(ROOT / "database/bootstrap.sql")
    assert "\\ir " not in sql
    assert "pg_advisory_lock" in sql
    assert "001_queue_reservation_reliability" in sql
    assert "002_queue_assignment_times" in sql
    assert "seed verification failed" in sql


def test_sql_include_cannot_escape_database_directory():
    with pytest.raises(ValueError):
        setup.expand_sql(ROOT / "README.md")


@pytest.mark.parametrize("service", ["station", "reservation", "queue"])
def test_role_setup_uses_owner_grants_and_quoted_psql_variable(service):
    sql = setup.role_sql(service, "test-only-password")
    assert "\\set pw 'test-only-password'" in sql
    assert "PASSWORD :'pw'" in sql
    assert "NOSUPERUSER" in sql
    assert "base64" not in sql
    assert f"{service}_svc" in sql


def test_setup_redacts_plain_and_base64_secret_values(monkeypatch):
    monkeypatch.setattr(setup, "SECRET_VALUES", ["unit-test-secret"])
    assert "unit-test-secret" not in setup.redact("password=unit-test-secret")
    assert "dW5pdC10ZXN0LXNlY3JldA==" not in setup.redact("dW5pdC10ZXN0LXNlY3JldA==")


def test_manifest_parser_accepts_consecutive_json_resources():
    text = '{"kind":"Service","metadata":{"name":"internal"}}\n{"kind":"Service","metadata":{"name":"public"}}'
    resources = setup.manifest_documents(text)
    assert [item["metadata"]["name"] for item in resources["items"]] == ["internal", "public"]


def test_manifest_parser_preserves_a_single_deployment():
    assert setup.manifest_documents('{"kind":"Deployment"}') == {"kind": "Deployment"}


@pytest.mark.parametrize("count", ["1", "3"])
def test_live_tests_refuse_nonempty_or_claimed_station_queue(monkeypatch, count):
    monkeypatch.setattr(setup, "k", lambda *args, **kwargs: count)
    with pytest.raises(RuntimeError, match="No integration tests were started"):
        setup.check_test_queue("kubernetes")


def test_live_tests_accept_empty_station_queue(monkeypatch):
    monkeypatch.setattr(setup, "k", lambda *args, **kwargs: "0\n")
    setup.check_test_queue("kubernetes")
