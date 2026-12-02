DARK = "--bg: #16191d"


def test_theme_cycle(client):
    page = client.get("/devices").text
    assert "Theme: dark" in page and DARK in page and "prefers-color-scheme" not in page
    r = client.post("/theme", data={"theme": "light", "back": "/devices?status=In+stock"}, follow_redirects=False)
    assert r.headers["location"] == "/devices?status=In+stock" and "theme=light" in r.headers["set-cookie"]
    page = client.get("/devices").text
    assert "Theme: light" in page and DARK not in page
    client.post("/theme", data={"theme": "auto", "back": "/devices"})
    page = client.get("/devices").text
    assert "Theme: auto" in page and "prefers-color-scheme: dark" in page
    client.post("/theme", data={"theme": "dark", "back": "/devices"})
    page = client.get("/devices").text
    assert "Theme: dark" in page and "prefers-color-scheme" not in page and DARK in page


def test_login_page_dark_by_default(client):
    from app.auth import require_login
    client.app.dependency_overrides.pop(require_login)
    assert DARK in client.get("/login").text


def test_theme_back_must_be_local(client):
    for bad in ("https://evil.example/", "//evil.example", "/\\evil"):
        r = client.post("/theme", data={"theme": "light", "back": bad}, follow_redirects=False)
        assert r.headers["location"] == "/devices"
