import os
import re

os.environ["DEMO_LOGIN"] = "1"
os.environ["MS_TENANT_ID"] = "test-tenant"
os.environ["MS_CLIENT_ID"] = "id"
os.environ["MS_CLIENT_SECRET"] = "secret"

import pytest
from fastapi.testclient import TestClient

from app import main
from app.db import connect
from app.seed import seed


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE", str(tmp_path / "web.db"))
    con = connect()
    seed(con)
    con.close()
    return TestClient(main.app)


def sign_in(client, name):
    return client.post("/login/demo", data={"account": f"demo:{name}"})


def test_pages_need_sign_in(client):
    assert client.get("/").url.path == "/login"
    assert client.post("/modules/SW1001", data={"choice": "10012"}).url.path == "/login"


def test_students_cannot_use_admin(client):
    sign_in(client, "ali")
    assert client.get("/admin").status_code == 403
    assert client.post("/admin/run").status_code == 403
    assert client.post("/admin/reset").status_code == 403


def test_demo_login_only_opens_demo_accounts(client, monkeypatch):
    assert client.post("/login/demo", data={"account": "fake:1"}).status_code == 404
    monkeypatch.setattr(main, "DEMO", False)
    assert sign_in(client, "ali").status_code == 404


def test_three_way_demo(client):
    sign_in(client, "cara")
    assert "Waiting" in client.post("/modules/SW1001", data={"choice": ["10011", ""]}).text
    sign_in(client, "admin")
    assert "3-way swap" in client.post("/admin/run").text
    sign_in(client, "ali")
    assert "Moved from 10011 to 10012" in client.get("/").text


def test_linked_demo(client):
    sign_in(client, "dana")
    home = client.post("/modules/SW1002", data={"choice": "10022"}).text
    assert "/modules/SW1003?link=SW1002" in home
    assert "selected>SW1002" in client.get("/modules/SW1003?link=SW1002").text
    home = client.post("/modules/SW1003", data={"choice": "10032", "link": "SW1002"}).text
    assert home.count("both move, or neither does") == 2 and "clashes with" not in home
    sign_in(client, "admin")
    client.post("/admin/run")
    sign_in(client, "dana")
    home = client.get("/").text
    assert "Moved from 10021 to 10022" in home and "Moved from 10031 to 10032" in home


def test_editing_keeps_waiting_time_and_cancel_covers_links(client):
    sign_in(client, "dana")
    client.post("/modules/SW1002", data={"choice": "10022"})
    sign_in(client, "admin")
    client.post("/admin/run")
    sign_in(client, "dana")
    assert "1 round missed" in client.post("/modules/SW1002", data={"choice": "10022"}).text
    client.post("/modules/SW1003", data={"choice": "10032", "link": "SW1002"})
    assert "Waiting" not in client.post("/modules/SW1003/cancel").text


@pytest.mark.parametrize("data", [
    {"choice": "10011"},                    # already held
    {"choice": "10021"},                    # another module
    {"choice": "10012", "link": "SW1002"},  # nothing to link to
])
def test_bad_requests_are_refused(client, data):
    sign_in(client, "ali")
    assert client.post("/modules/SW1001", data=data).status_code == 400


def microsoft(monkeypatch, **claims):
    async def token(request):
        return {"userinfo": claims}
    monkeypatch.setattr(main.oauth.microsoft, "authorize_access_token", token)


def test_microsoft_sign_in(client, monkeypatch):
    microsoft(monkeypatch, tid="test-tenant", oid="abc", name="<b>New</b>", email="new@example.edu")
    home = client.get("/login/microsoft/callback").text
    assert len(set(re.findall(r'href="/modules/(\w+)"', home))) == 4 and "<b>New</b>" not in home
    assert client.get("/admin").status_code == 403
    client.get("/login/microsoft/callback")
    con = connect()
    assert con.execute("SELECT COUNT(*) FROM student WHERE account_id = 'ms:abc'").fetchone()[0] == 1


def test_other_organisations_are_refused(client, monkeypatch):
    microsoft(monkeypatch, tid="elsewhere", oid="abc", name="Eve", email="eve@example.edu")
    assert "university account" in client.get("/login/microsoft/callback").text
    assert client.get("/").url.path == "/login"


def test_timetable_links_each_module(client):
    sign_in(client, "dana")
    home = client.get("/").text
    assert 'class="block" href="/modules/SW1002"' in home
    assert len(set(re.findall(r'class="block" href="/modules/(\w+)"', home))) == 4
    assert 'class="block waiting"' in client.post("/modules/SW1002", data={"choice": "10022"}).text


def test_timetable_layout():
    grid = main.timetable([([(1, 570, 690, "odd")], {"code": "M"})])
    block = grid["blocks"][0]
    assert grid["hours"][0] == (2, "09:00") and grid["days"] == ["Mon", "Tue", "Wed", "Thu", "Fri"]
    assert (block["column"], block["row"], block["end"]) == (3, 3, 7)
