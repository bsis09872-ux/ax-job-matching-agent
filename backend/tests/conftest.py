"""Offline tests never consume process credentials or open network sockets.

The socket guard covers Python sockets only. psycopg connects through libpq, which
opens its own sockets, so the database variables are cleared as well. Tests that
need a real PostgreSQL read JOB_MATCHING_TEST_DATABASE_URL as their explicit
opt-in; it is deliberately not cleared here.
"""

import socket
import threading

import pytest


@pytest.fixture(autouse=True)
def offline_environment(monkeypatch):
    def blocked(*_args, **_kwargs):
        raise AssertionError("Network access is forbidden in offline tests")

    original_pair = socket.socketpair
    original_connect = socket.socket.connect
    local = threading.local()

    def guarded_connect(sock, address):
        # Windows implements asyncio's internal socketpair with a loopback socket.
        # Permit only that implementation, never application connections.
        if getattr(local, "creating_pair", False) and address[0] in {
            "127.0.0.1",
            "::1",
        }:
            return original_connect(sock, address)
        return blocked()

    def local_socketpair(*args, **kwargs):
        local.creating_pair = True
        try:
            return original_pair(*args, **kwargs)
        finally:
            local.creating_pair = False

    monkeypatch.setattr(socket, "socketpair", local_socketpair)
    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", blocked)
    monkeypatch.setattr(socket, "create_connection", blocked)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)
    for key in (
        "GOOGLE_CLOUD_PROJECT",
        "GOOGLE_DRIVE_FOLDER_ID",
        "GOOGLE_OAUTH_CLIENT_FILE",
        "GOOGLE_OAUTH_TOKEN_FILE",
        "GOOGLE_DRIVE_MCP_URL",
        "GOOGLE_APPLICATION_CREDENTIALS",
        "OPENAI_API_KEY",
        "NOTION_TOKEN",
        "NOTION_ENV",
        "NOTION_DEV_TOKEN",
        "NOTION_DEV_DATABASE_ID",
        "NOTION_PROD_TOKEN",
        "NOTION_PROD_DATABASE_ID",
        "NOTION_MCP_HOST",
        "NOTION_MCP_PORT",
        "NOTION_MCP_URL",
        "NOTION_MCP_AUTH_TOKEN",
        "NOTION_MCP_ALLOWED_HOSTS",
        "SALARY_MCP_HOST",
        "SALARY_MCP_PORT",
        "SALARY_MCP_URL",
        "SALARY_MCP_AUTH_TOKEN",
        "SALARY_MCP_ALLOWED_HOSTS",
        "LANGFUSE_SECRET_KEY",
        "DATABASE_URL",
        "POSTGRES_USER",
        "POSTGRES_PASSWORD",
        "POSTGRES_DB",
        "POSTGRES_PORT",
        "JOB_MATCHING_CHECKPOINTER",
        "JOB_MATCHING_DB_POOL_MIN_SIZE",
        "JOB_MATCHING_DB_POOL_MAX_SIZE",
        "JOB_MATCHING_DB_POOL_TIMEOUT_SECONDS",
    ):
        monkeypatch.delenv(key, raising=False)
