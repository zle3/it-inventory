KOTONE = "--bg: #2d2d3f"
DARK = "--bg: #16191d"
LIGHT = "--bg: #f5f5f7"


def pressed(page, theme):
    return f'value="{theme}" aria-pressed="true"' in page


def test_theme_buttons(client):
    page = client.get("/devices").text
    assert KOTONE in page and DARK not in page and pressed(page, "kotone")
    r = client.post("/theme", data={"theme": "light", "back": "/devices?status=In+stock"}, follow_redirects=False)
    assert r.headers["location"] == "/devices?status=In+stock" and "theme=light" in r.headers["set-cookie"]
    page = client.get("/devices").text
    assert LIGHT in page and KOTONE not in page and pressed(page, "light")
    client.post("/theme", data={"theme": "dark", "back": "/devices"})
    page = client.get("/devices").text
    assert DARK in page and pressed(page, "dark") and not pressed(page, "kotone")
    client.post("/theme", data={"theme": "kotone", "back": "/devices"})
    page = client.get("/devices").text
    assert KOTONE in page and pressed(page, "kotone")


def test_old_auto_cookie_falls_back_to_kotone(client):
    client.cookies.set("theme", "auto")
    page = client.get("/devices").text
    assert KOTONE in page and "prefers-color-scheme" not in page


def test_login_page_kotone_by_default(client):
    from app.auth import require_login
    client.app.dependency_overrides.pop(require_login)
    assert KOTONE in client.get("/login").text


def test_theme_back_must_be_local(client):
    for bad in ("https://evil.example/", "//evil.example", "/\\evil"):
        r = client.post("/theme", data={"theme": "light", "back": bad}, follow_redirects=False)
        assert r.headers["location"] == "/devices"


def test_module_switcher(client):
    page = client.get("/devices").text
    assert 'popovertarget="apps"' in page and "Kotone ITSM" in page
    assert '<a class="app-tile" href="/devices" aria-current="page">' in page and '<a class="app-tile" href="/tickets">' in page
    assert page.count('class="app-icon"') == 2
    assert '<a href="/supplies"' in page  # inventory nav
    page = client.get("/tickets").text
    assert '<a class="app-tile" href="/tickets" aria-current="page">' in page and '<a href="/supplies"' not in page


def test_closed_switcher_menu_is_hidden(client):
    """The switcher menu is a <nav> inside the top bar: the bar's nav styles must not show it while closed."""
    page = client.get("/devices").text
    assert ".apps:not(:popover-open) { display: none; }" in page
    assert ".topbar nav {" not in page and ".topbar nav a" not in page
