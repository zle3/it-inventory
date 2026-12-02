"""Cross-site request check: unsafe methods from other sites are refused."""
import pytest

from app.security import is_cross_site


def post(client, **headers):
    return client.post("/login", data={"password": "x"}, headers=headers, follow_redirects=False)


@pytest.mark.parametrize("site", ["cross-site", "same-site"])
def test_cross_site_post_refused(client, site):
    assert post(client, **{"Sec-Fetch-Site": site}).status_code == 403


def test_foreign_origin_refused(client):
    assert post(client, Origin="http://evil.example").status_code == 403
    assert post(client, Origin="null").status_code == 403


def test_foreign_origin_refused_even_if_site_says_same_origin(client):
    assert post(client, **{"Sec-Fetch-Site": "same-origin", "Origin": "http://evil.example"}).status_code == 403


def test_referer_is_not_enforced(client):
    assert post(client, Referer="http://evil.example/page").status_code != 403


@pytest.mark.parametrize("h", [{"Sec-Fetch-Site": "same-origin"}, {"Sec-Fetch-Site": "none"},
                               {"Origin": "http://testserver"}, {"Referer": "http://testserver/login"}, {}])
def test_same_origin_and_headerless_post_accepted(client, h):
    assert post(client, **h).status_code != 403


def test_safe_methods_never_refused(client):
    assert client.get("/login", headers={"Sec-Fetch-Site": "cross-site"}).status_code != 403


def test_other_unsafe_methods():
    for m in ("PUT", "PATCH", "DELETE", "POST"):
        assert is_cross_site(m, {"sec-fetch-site": "cross-site"})
    assert not is_cross_site("GET", {"sec-fetch-site": "cross-site"})


def test_null_origin_with_same_origin_site_accepted(client):
    # Referrer-Policy no-referrer makes browsers send Origin: null on same-origin form posts
    for site in ("same-origin", "none"):
        assert post(client, **{"Origin": "null", "Sec-Fetch-Site": site}).status_code != 403


@pytest.mark.parametrize("site", ["cross-site", "same-site"])
def test_null_origin_with_cross_site_refused(client, site):
    assert post(client, **{"Origin": "null", "Sec-Fetch-Site": site}).status_code == 403


def test_null_origin_without_sec_fetch_site_refused(client):
    assert post(client, Origin="null").status_code == 403
