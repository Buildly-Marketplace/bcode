from uuid import uuid4

import pytest

from bb_code import labs, labs_board, labs_mcp


def test_opt_in(monkeypatch, tmp_path):
    monkeypatch.delenv("LABS_BOARD_WRITES", raising=False)
    assert not labs_board.tools()
    with pytest.raises(ValueError):
        labs.save(tmp_path, {"enabled": True, "write_enabled": True})
    monkeypatch.setenv("LABS_BOARD_WRITES", "1")
    monkeypatch.delenv("BUILDLY_ORGANIZATION_UUID", raising=False)
    assert not labs_board.tools()


def test_board_tools(monkeypatch):
    org, product, uid = [str(uuid4()) for _ in range(3)]
    monkeypatch.setenv("LABS_BOARD_WRITES", "1")
    monkeypatch.setenv("BUILDLY_ORGANIZATION_UUID", org)
    monkeypatch.setenv("BUILDLY_PRODUCT_UUID", product)
    tools = labs_board.tools()
    assert sum(not t["annotations"]["readOnlyHint"] for t in tools) == 6
    monkeypatch.setattr(labs_mcp, "TOOLS", tools)
    calls = []
    monkeypatch.setattr(labs_board, "request_json", lambda *args: calls.append(args[2:]))
    for args in ({}, {"id": uid}, {"name": "x", "id": "../"}, {"id": uid, "name": " "},
                 {"id": uid, "product_id": uid}, {"id": uid, "order_id": True}):
        with pytest.raises(ValueError):
            labs_mcp.call("labs_update_status", args)
    assert not calls
    labs_mcp.call("labs_update_issue", {"id": uid, "description": ""})
    assert calls == [(f"organizations/{org}/products/{product}/board/issues/{uid}",
                      {}, "PATCH", {"description": ""})]
    monkeypatch.setenv("LABS_BOARD_WRITES", "0")
    with pytest.raises(ValueError):
        labs_mcp.call("labs_create_status", {"name": "Open"})


def test_workspace_write_binding(tmp_path, monkeypatch):
    monkeypatch.setattr(labs.providers, "data_directory", lambda: tmp_path)
    monkeypatch.setattr(labs, "_token", lambda base: "fixture")
    org, product = str(uuid4()), str(uuid4())
    monkeypatch.setattr(labs, "_catalog", lambda *a: [{"id": product, "organization_uuid": org}])
    payload = dict(enabled=True, write_enabled=True, workspace=str(tmp_path.resolve()),
                   organization_id=org, product_id=product)
    for key, value in [("enabled", False), ("workspace", "/other"), ("organization_id", str(uuid4()))]:
        with pytest.raises(ValueError):
            labs.save(tmp_path, {**payload, key: value})
    assert labs.save(tmp_path, payload)["write_enabled"]
    env = labs.runtime_server(tmp_path)["buildly_labs"]["environment"]
    assert env["LABS_BOARD_WRITES"] == "1" and env["BUILDLY_ORGANIZATION_UUID"] == org
    assert not labs.runtime_server(tmp_path / "other")
    labs.save(tmp_path, {**payload, "write_enabled": False})
    assert labs.runtime_server(tmp_path)["buildly_labs"]["environment"]["LABS_BOARD_WRITES"] == "0"
