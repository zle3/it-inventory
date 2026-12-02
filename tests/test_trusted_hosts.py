def test_foreign_host_rejected(client):
    assert client.get("/health", headers={"host": "evil.example"}).status_code == 400


def test_localhost_allowed(client):
    assert client.get("/health", headers={"host": "127.0.0.1:8080"}).status_code == 200
