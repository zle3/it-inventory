def test_select_script_served_and_linked(client):
    r = client.get("/static/select.js")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/javascript")
    assert "shiftKey" in r.text
    page = client.get("/devices").text
    assert '<script src="/static/select.js"></script>' in page and "script-src 'self'" in client.get("/devices").headers["content-security-policy"]
