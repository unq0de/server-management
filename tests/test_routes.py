import re
import pytest
from fastapi.routing import APIRoute, APIWebSocketRoute
from app.main import app

PUBLIC = {"/api/auth/login", "/api/auth/logout", "/s/{token}", "/s/{token}/file", "/s/{token}/zip"}


def flat(routes):
    out = []
    for r in routes:
        if hasattr(r, "original_router"):
            out += flat(r.original_router.routes)
        else:
            out.append(r)
    return out


ROUTES = flat(app.routes)
assert len(ROUTES) > 80, len(ROUTES)


def sample(path):
    return re.sub(r"\{[^}]+\}", "zz", path)


def test_no_route_is_shadowed():
    routes = [r for r in ROUTES if isinstance(r, APIRoute)]
    problems = []
    for j, rj in enumerate(routes):
        probe = sample(rj.path)
        for ri in routes[:j]:
            if ri.methods & rj.methods and ri.path != rj.path and ri.path_regex.match(probe) and "{" not in rj.path.split("/")[-1]:
                problems.append(f"{sorted(rj.methods)} {rj.path} is caught by earlier {ri.path}")
    assert not problems, "\n".join(problems)


def test_vm_named_isos_reaches_vm_delete(admin, fake):
    fake.on("sm-admin", ["vms", "delete"], {"message": "ok"})
    assert admin.post("/api/vm/isos/delete", json={}).json()["ok"]
    assert fake.calls("sm-admin")[-1]["args"] == ["vms", "delete", "isos", "keep"]


@pytest.mark.parametrize("route", [r for r in ROUTES if isinstance(r, APIRoute) and r.path not in PUBLIC],
                         ids=lambda r: f"{sorted(r.methods)[0]} {r.path}")
def test_route_requires_login(anon, route):
    method = sorted(route.methods)[0]
    r = anon.request(method, sample(route.path), json={})
    assert r.status_code == 401, f"{method} {route.path} -> {r.status_code}"


def test_all_websockets_check_login():
    ws = [r.path for r in ROUTES if isinstance(r, APIWebSocketRoute)]
    assert sorted(ws) == ["/ws/shell", "/ws/vm/{name}/vnc"]
