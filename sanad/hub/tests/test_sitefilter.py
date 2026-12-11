"""Blocked sites (sitefilter.py + /api/admin/sites): the router is a fake that keeps the parental-control
state in memory and renders it the way the real HG8145X6-10 does. No network, no real router."""
import importlib
import sys
import threading
import types
import urllib.parse

import pytest

from net import router as R
from net import sitefilter as SF

TPL = "InternetGatewayDevice.X_HW_Security.ParentalCtrl.Templates"
MAC = "InternetGatewayDevice.X_HW_Security.ParentalCtrl.MAC"


def esc(s):
    """The router escapes punctuation in its JS strings ('example\\x2ecom')."""
    return "".join(c if c.isalnum() else "\\x%02x" % ord(c) for c in s)


class FakeRouter:
    def __init__(self, templates=None, children=None, urls=None):
        self.lock = threading.RLock()
        self.logged_in = True
        self.templates = templates if templates is not None else [{"id": "1", "name": "template", "policy": "0", "on": "0"}]
        self.children = children or []           # [(mac_id, mac, template_id)]
        self.urls = urls or []                   # [(template_id, url_id, url)]
        self.posts = []                          # (path, dict of form fields)
        self.ignore = set()                      # kinds of change the "router" silently drops
        self.next_id = 10

    def _nid(self):
        self.next_id += 1
        return str(self.next_id)

    def page(self):
        tl = ",".join(f'new TemplatesListClass("{TPL}.{t["id"]}","{esc(t["name"])}","{t["policy"]}","{t["on"]}","","","0","0","0")'
                      for t in self.templates)
        ch = ",".join(f'new ChildListClass("{MAC}.{i}","{esc(m)}","Sanad","{t}")' for i, m, t in self.children)
        ul = ",".join(f'new UrlFilterUrlAddress("{TPL}.{t}.UrlFilter.{i}","{esc(u)}")' for t, i, u in self.urls)
        return (f"var ChildListArray = new Array({ch + ',' if ch else ''}null);\n"
                f"var TemplatesListArray;\nTemplatesListArray = new Array({tl + ',' if tl else ''}null);\n"
                f"var UrlValueArrayAll = new Array({ul + ',' if ul else ''}null);\n")

    def _protected(self, path, marker, method="GET"):
        if not self.logged_in:
            raise R.NotLoggedIn()
        if path.startswith(SF.INFO_PAGE):
            return self.page()
        if path.startswith(SF.URL_PAGE):
            return '<input type="hidden" name="onttoken" id="hwonttoken" value="abc123">'
        raise AssertionError("unexpected page " + path)

    def _req(self, method, path, data=None, timeout=20):
        assert method == "POST"
        form = dict(urllib.parse.parse_qsl(urllib.parse.urlencode(data), keep_blank_values=True))
        assert form.get("x.X_HW_Token") == "abc123"
        self.posts.append((path, form))
        q = urllib.parse.parse_qs(path.split("?", 1)[1])
        if path.startswith("/add.cgi") and q.get("x_SAVE_A") == [TPL]:
            if "template" not in self.ignore:
                self.templates.append({"id": self._nid(), "name": form["x_SAVE_A.Name"], "policy": "0", "on": "0"})
        elif path.startswith("/add.cgi") and q.get("x") == [MAC]:
            if "bind" not in self.ignore:
                self.children.append((self._nid(), form["x.MACAddress"], form["x.TemplateInst"]))
        elif path.startswith("/add.cgi") and q["x"][0].endswith(".UrlFilter"):
            if "url" not in self.ignore:
                self.urls.append((q["x"][0].split(".")[-2], self._nid(), form["x.UrlAddress"]))
        elif path.startswith("/set.cgi"):
            t = next(t for t in self.templates if q["x"][0] == f"{TPL}.{t['id']}")
            if "x.UrlFilterPolicy" in form and "policy" not in self.ignore:
                t["policy"] = form["x.UrlFilterPolicy"]
            if "x.UrlFilterRight" in form:
                t["on"] = form["x.UrlFilterRight"]
        elif path.startswith("/del.cgi"):
            gone = {k for k in form if k != "x.X_HW_Token"}
            if "del" not in self.ignore:
                self.urls = [u for u in self.urls if f"{TPL}.{u[0]}.UrlFilter.{u[1]}" not in gone]
        else:
            raise AssertionError("unexpected post " + path)
        return ""

    def sanad(self):
        return next(t for t in self.templates if t["name"] == "Sanad")


@pytest.fixture
def fake(tmp_path, monkeypatch):
    monkeypatch.setattr(SF, "NOTES_FILE", tmp_path / "blocked_sites.json")
    monkeypatch.setattr(SF.time, "sleep", lambda s: None)
    rt = FakeRouter()
    monkeypatch.setattr(SF.sites, "rt", rt)
    return rt


# ---------------------------------------------------------------- input
@pytest.mark.parametrize("typed, host", [
    ("tiktok.com", "tiktok.com"),
    ("  TikTok.COM  ", "tiktok.com"),
    ("https://www.tiktok.com/@someone?lang=ar#top", "tiktok.com"),
    ("http://user:pw@Example.com:8080/x", "example.com"),
    ("www.youtube.com", "youtube.com"),
    ("m.youtube.com/watch?v=1", "m.youtube.com"),
    ("*.example.org", "example.org"),
    ("example.com.", "example.com"),
    ("www.co", "www.co"),                     # a real two-label name is kept as it is
    ("مثال.com", "xn--mgbh0fb.com"),           # IDN -> punycode
    ("ftp://files.example.net", "files.example.net"),
])
def test_normalize(typed, host):
    assert SF.normalize(typed) == host


@pytest.mark.parametrize("typed", ["", "   ", "1.2.3.4", "http://10.0.0.1/x", "[::1]", "2001:db8::1", "localhost",
                                   "exa mple.com", "-bad-.com", "a..com", "example.123", "x" * 64 + ".com", "under_score.com"])
def test_normalize_rejects(typed):
    with pytest.raises(SF.BadSite):
        SF.normalize(typed)


def test_display_and_warning():
    assert SF.display("xn--mgbh0fb.com") == "مثال.com"
    assert SF.display("tiktok.com") == "tiktok.com"
    assert SF.overlap_warning("x.com") and "netflix.com" in SF.overlap_warning("x.com")
    assert SF.overlap_warning("fb.com") and SF.overlap_warning("t.co") and SF.overlap_warning("kick.com")
    assert SF.overlap_warning("tiktok.com") == "" and SF.overlap_warning("m.youtube.com") == ""


def test_parse_info_unescapes():
    rt = FakeRouter(templates=[{"id": "2", "name": "Sanad", "policy": "0", "on": "1"}],
                    children=[("1", "FF:FF:FF:FF:FF:FF", "2")], urls=[("2", "1", "example.com")])
    info = SF.parse_info(rt.page())
    assert info["templates"][0] == {"domain": TPL + ".2", "id": "2", "name": "Sanad", "policy": "0", "url_on": "1",
                                    "duration_policy": "0", "duration_on": "0"}
    assert info["children"][0]["mac"] == "FF:FF:FF:FF:FF:FF" and info["children"][0]["template"] == "2"
    assert info["urls"] == [{"domain": TPL + ".2.UrlFilter.1", "url": "example.com"}]


# ---------------------------------------------------------------- block / unblock
def test_first_block_sets_up_template_and_binding(fake):
    assert SF.sites.block("example.com") == 1
    t = fake.sanad()
    assert t["policy"] == "0" and t["on"] == "1"                     # blacklist, filter on
    assert fake.children == [(fake.children[0][0], "FF:FF:FF:FF:FF:FF", t["id"])]
    assert [u[2] for u in fake.urls] == ["example.com"]                # one entry covers www. (router matches "contains")
    assert fake.templates[0] == {"id": "1", "name": "template", "policy": "0", "on": "0"}   # the router's own template untouched
    s = SF.sites.state()
    assert s["active"] and s["used"] == 1 and s["max"] == 128 and s["problem"] == ""
    assert s["sites"][0]["host"] == "example.com" and s["sites"][0]["added"]


def test_second_block_only_adds_the_url(fake):
    SF.sites.block("example.com")
    n = len(fake.posts)
    assert SF.sites.block("example.org") == 1
    assert [p for p, _ in fake.posts[n:]] == [f"/add.cgi?x={TPL}.{fake.sanad()['id']}.UrlFilter{SF.NOFILE}"]
    assert SF.sites.block("www.example.org".removeprefix("www.")) == 0       # already there: nothing sent
    assert len(fake.posts) == n + 1


def test_whitelist_template_is_switched_to_blacklist_before_enabling(fake):
    fake.templates.append({"id": "5", "name": "Sanad", "policy": "1", "on": "0"})
    SF.sites.block("example.com")
    sets = [f for p, f in fake.posts if p.startswith("/set.cgi")]
    assert sets[0].get("x.UrlFilterPolicy") == "0" and sets[1].get("x.UrlFilterRight") == "1"
    assert fake.sanad()["policy"] == "0"


def test_never_enables_a_whitelist(fake):
    fake.templates.append({"id": "5", "name": "Sanad", "policy": "1", "on": "0"})
    fake.ignore.add("policy")                                         # router keeps whitelist
    with pytest.raises(R.RouterError) as e:
        SF.sites.block("example.com")
    assert str(e.value) == "whitelist" and "whitelist" in SF.error_text(e.value)
    assert not any("x.UrlFilterRight" in f for _, f in fake.posts)
    assert fake.sanad()["on"] == "0" and not fake.children and not fake.urls


@pytest.mark.parametrize("children, key", [
    ([("1", "AA:BB:CC:DD:EE:FF", "1")], "per_device"),
    ([("1", "FF:FF:FF:FF:FF:FF", "1")], "other_template"),
])
def test_other_parental_control_is_left_alone(fake, children, key):
    fake.children = list(children)
    with pytest.raises(R.RouterError) as e:
        SF.sites.block("example.com")
    assert str(e.value) == key and fake.posts == []
    assert SF.sites.state()["problem"] == SF.ERRORS[key] and not SF.sites.state()["active"]


def test_limit(fake):
    fake.templates.append({"id": "5", "name": "Sanad", "policy": "0", "on": "1"})
    fake.children = [("1", "FF:FF:FF:FF:FF:FF", "5")]
    fake.urls = [("5", str(i), f"site{i}.com") for i in range(SF.MAX_SITES)]
    with pytest.raises(R.RouterError) as e:
        SF.sites.block("example.com")
    assert str(e.value) == "full" and "128" in SF.error_text(e.value) and fake.posts == []
    assert SF.sites.block("site3.com") == 0                      # already listed is fine even when full


def test_template_limit(fake):
    fake.templates = [{"id": str(i), "name": f"t{i}", "policy": "0", "on": "0"} for i in range(1, 9)]
    with pytest.raises(R.RouterError) as e:
        SF.sites.block("example.com")
    assert str(e.value) == "templates" and fake.posts == []


@pytest.mark.parametrize("what", ["url", "bind", "template"])
def test_router_that_does_not_save_raises_verify(fake, what):
    fake.ignore.add(what)
    with pytest.raises(R.RouterError) as e:
        SF.sites.block("example.com")
    assert str(e.value) == "verify"
    assert "example.com" not in SF.load_notes()


def test_unblock(fake):
    SF.sites.block("example.com")
    SF.sites.block("example.org")
    tid = fake.sanad()["id"]
    fake.urls.append((tid, "99", "http://www.Example.com/"))          # typed by hand in the router's page
    SF.sites.unblock("example.com")
    assert [u[2] for u in fake.urls] == ["example.org"]
    dels = [f for p, f in fake.posts if p.startswith("/del.cgi")]
    assert len(dels) == 1 and len(dels[0]) == 3                       # both entries in one request + token
    assert "example.com" not in SF.load_notes() and "example.org" in SF.load_notes()
    n = len(fake.posts)
    SF.sites.unblock("nothere.com")                                   # nothing to do: no request
    assert len(fake.posts) == n


def test_unblock_verify(fake):
    SF.sites.block("example.com")
    fake.ignore.add("del")
    with pytest.raises(R.RouterError) as e:
        SF.sites.unblock("example.com")
    assert str(e.value) == "verify"


def test_session_ended(fake):
    fake.logged_in = False
    with pytest.raises(R.NotLoggedIn):
        SF.sites.state()
    with pytest.raises(R.NotLoggedIn):
        SF.sites.block("example.com")


def test_state_without_template(fake):
    s = SF.sites.state()
    assert s == {"logged_in": True, "active": False, "problem": "", "sites": [], "used": 0, "max": SF.MAX_SITES}


# ---------------------------------------------------------------- apps (one service = website + its app's names)
def test_service_lists_are_safe_for_the_router():
    seen = set()
    for svc in SF.SERVICES:
        for h in svc["hosts"]:
            assert SF.normalize(h) == h, h                   # what the router gets is a clean name
            assert SF.overlap_warning(h) == "", h            # never a short name that also catches other sites
            assert h not in seen, h
            seen.add(h)
            assert SF.service_of(h) is svc


@pytest.mark.parametrize("typed, name", [("youtube.com", "YouTube"), ("m.youtube.com", "YouTube"), ("youtu.be", "YouTube"),
                                         ("tiktok.com", "TikTok"), ("x.com", "X (Twitter)"), ("example.com", None),
                                         ("notyoutube.com", None)])
def test_service_of(typed, name):
    svc = SF.service_of(typed)
    assert (svc and svc["name"]) == name


def test_group_hosts():
    yt = SF.service_of("youtube.com")["hosts"]
    assert SF.group_hosts("youtube.com") == yt and SF.group_hosts("m.youtube.com") == yt     # sub.youtube.com is inside youtube.com
    assert "youtubei.googleapis.com" in yt and "googlevideo.com" in yt and "ytimg.com" in yt   # what the YouTube app uses (J6 test)
    assert SF.group_hosts("x.com") == ["x.com", "twitter.com", "twimg.com"]                    # alias only when typed
    assert "x.com" not in SF.group_hosts("twitter.com")
    assert SF.group_hosts("example.com") == ["example.com"]


def test_block_app_adds_every_name_and_lists_one_row(fake):
    yt = SF.service_of("youtube.com")["hosts"]
    assert SF.sites.block("youtube.com") == len(yt)
    assert [u[2] for u in fake.urls] == yt
    SF.sites.block("example.com")
    s = SF.sites.state()
    assert s["used"] == len(yt) + 1
    assert [r["name"] for r in s["sites"]] == ["example.com", "YouTube"]
    row = s["sites"][1]
    assert row["app"] and row["missing"] == 0 and len(row["hosts"]) == len(yt) and row["added"] and "Drive" in row["note"]
    assert SF.sites.block("www.youtube.com".removeprefix("www.")) == 0    # all there: nothing sent


def test_old_website_only_block_is_finished_by_blocking_again(fake):
    fake.templates.append({"id": "5", "name": "Sanad", "policy": "0", "on": "1"})
    fake.children = [("1", "FF:FF:FF:FF:FF:FF", "5")]
    fake.urls = [("5", "1", "youtube.com")]                          # blocked before app groups existed
    row = SF.sites.state()["sites"][0]
    assert row["name"] == "YouTube" and row["missing"] == len(SF.service_of("youtube.com")["hosts"]) - 1
    assert SF.sites.block("youtube.com") == row["missing"]
    assert SF.sites.state()["sites"][0]["missing"] == 0


def test_unblock_app_removes_the_whole_group_only(fake):
    SF.sites.block("tiktok.com")
    SF.sites.block("example.com")
    fake.urls.append((fake.sanad()["id"], "99", "http://www.tiktokcdn.com/"))   # typed by hand in the router's page
    SF.sites.unblock("tiktok.com")
    assert [u[2] for u in fake.urls] == ["example.com"]
    assert set(SF.load_notes()) == {"example.com"}


def test_app_group_respects_the_limit(fake):
    fake.templates.append({"id": "5", "name": "Sanad", "policy": "0", "on": "1"})
    fake.children = [("1", "FF:FF:FF:FF:FF:FF", "5")]
    fake.urls = [("5", str(i), f"site{i}.com") for i in range(SF.MAX_SITES - 3)]   # 3 free, TikTok needs more
    with pytest.raises(R.RouterError) as e:
        SF.sites.block("tiktok.com")
    assert str(e.value) == "full" and fake.posts == []


# ---------------------------------------------------------------- HTTP routes
@pytest.fixture
def client(fake, monkeypatch):
    """routes_net with a stand-in for server.py (importing the real one would log into the hub's log file)."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    events = []

    async def event(kind, text):
        events.append((kind, text))
    from drive import phonestore                    # routes_net sets these from settings when imported; put them back after
    for k in ("QUOTA", "QUOTA_AUTO", "ENCRYPT_CARD"):
        monkeypatch.setattr(phonestore, k, getattr(phonestore, k))
    monkeypatch.setitem(sys.modules, "server", types.SimpleNamespace(ui=types.SimpleNamespace(event=event),
                                                                     settings={"drive": {}}))
    import routes                                   # a fresh routes.routes_net on the stub; the real one comes back after
    had = "routes_net" in vars(routes)
    monkeypatch.delattr(routes, "routes_net", raising=False)
    monkeypatch.delitem(sys.modules, "routes.routes_net", raising=False)
    rn = importlib.import_module("routes.routes_net")
    monkeypatch.setattr(R.router, "logged_in", True)
    monkeypatch.setattr(R, "saved_user", lambda: "root")
    app = FastAPI()
    app.include_router(rn.router)
    c = TestClient(app)
    c.events = events
    yield c
    sys.modules.pop("routes.routes_net", None)
    if not had:
        vars(routes).pop("routes_net", None)


def test_routes_block_and_list(client, fake):
    r = client.post("/api/admin/sites/block", json={"site": "https://www.Example.com/foo"})
    assert r.status_code == 200 and r.json()["site"] == "example.com" and "Blocked example.com" in r.json()["text"]
    assert client.events and client.events[-1][0] == "network"
    j = client.get("/api/admin/sites").json()
    assert j["active"] and [s["host"] for s in j["sites"]] == ["example.com"]
    r = client.post("/api/admin/sites/unblock", json={"site": "example.com"})
    assert r.status_code == 200 and not fake.urls


def test_routes_short_name_needs_confirm(client, fake):
    r = client.post("/api/admin/sites/block", json={"site": "kick.com"})
    assert r.status_code == 409 and r.json()["confirm"] and not fake.posts
    r = client.post("/api/admin/sites/block", json={"site": "kick.com", "force": True})
    assert r.status_code == 200 and [u[2] for u in fake.urls] == ["kick.com"]
    r = client.post("/api/admin/sites/block", json={"site": "x.com", "force": True})        # X: the short name + its app's names
    assert [u[2] for u in fake.urls] == ["kick.com", "x.com", "twitter.com", "twimg.com"]


def test_routes_refuse_bad_requests(client, fake):
    assert client.post("/api/admin/sites/block", json={"site": "a.com"}, headers={"Origin": "http://evil.example"}).status_code == 403
    assert client.post("/api/admin/sites/block", content="site=a.com",
                       headers={"Content-Type": "application/x-www-form-urlencoded"}).status_code == 403
    assert client.post("/api/admin/sites/nuke", json={"site": "a.com"}).status_code == 400
    r = client.post("/api/admin/sites/block", json={"site": "1.2.3.4"})
    assert r.status_code == 400 and "IP" in r.json()["text"]
    assert client.post("/api/admin/sites/block", json={"site": 5}).status_code == 400
    assert client.post("/api/admin/sites/block", content="{oops", headers={"Content-Type": "application/json"}).status_code == 400
    assert fake.posts == []


def test_routes_login_and_router_errors(client, fake, monkeypatch):
    monkeypatch.setattr(R.router, "logged_in", False)
    state = client.get("/api/admin/sites").json()
    assert state.pop("address").startswith("http://") and state == {"logged_in": False, "saved_user": "root"}
    r = client.post("/api/admin/sites/block", json={"site": "example.com"})
    assert r.status_code == 401 and r.json()["login"]
    monkeypatch.setattr(R.router, "logged_in", True)
    fake.logged_in = False                                            # router dropped the session
    r = client.post("/api/admin/sites/block", json={"site": "example.com"})
    assert r.status_code == 401 and r.json()["login"]
    fake.logged_in = True
    fake.children = [("1", "AA:BB:CC:DD:EE:FF", "1")]
    r = client.post("/api/admin/sites/block", json={"site": "example.com"})
    assert r.status_code == 502 and r.json()["text"] == SF.ERRORS["per_device"]


def test_routes_app_messages(client, fake):
    r = client.post("/api/admin/sites/block", json={"site": "https://www.youtube.com/watch?v=1"})
    assert r.status_code == 200 and r.json()["text"] == "Blocked YouTube on every device at home (the website and the app)."
    r = client.post("/api/admin/sites/block", json={"site": "youtube.com"})
    assert r.json()["text"] == "YouTube is on the website block list."
    r = client.post("/api/admin/sites/unblock", json={"site": "youtube.com"})
    assert r.json()["text"] == "Unblocked YouTube." and not fake.urls
    r = client.post("/api/admin/sites/block", json={"site": "x.com"})            # the alias still needs the short-name OK
    assert r.status_code == 409
