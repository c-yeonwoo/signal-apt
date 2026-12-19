"""Open tabs must be able to detect a UI deployment without exposing market data."""

from fastapi.testclient import TestClient

from realty_signal import api


def test_index_and_public_version_share_a_content_revision():
    client = TestClient(api.app)
    page = client.get("/")
    version_response = client.get("/api/client-version")

    assert page.status_code == version_response.status_code == 200
    styles = client.get("/assets/journey.css")
    assert styles.status_code == 200 and styles.headers["content-type"].startswith("text/css")
    assert "/assets/journey.css" in client.get("/login").text and "#marketBrief" in styles.text
    assert "/assets/explore.css" in page.text and "authGate" not in page.text
    version = version_response.json()["client_version"]
    assert version and version in page.text
    assert api._CLIENT_VERSION_MARKER not in page.text
    assert page.headers["etag"] == f'W/"{version}"'
    assert page.headers["cache-control"] == "no-cache, must-revalidate"
    assert version_response.headers["cache-control"] == "no-store"
    cached = client.get("/", headers={"If-None-Match": page.headers["etag"]})
    assert cached.status_code == 304 and not cached.content


def test_revision_changes_for_same_length_html_or_js_edits(tmp_path):
    html = tmp_path / "index.html"
    script = tmp_path / "signal-v2.js"
    html.write_text("<html>a</html>", encoding="utf-8")
    script.write_text("const x=1", encoding="utf-8")
    funding = tmp_path / "presale-funding.js"
    funding.write_text("const y=1")
    css = tmp_path / "journey.css"
    css.write_text("body{margin:0}")
    for name in ("explore.html", "explore.css", "explore.js"):
        (tmp_path / name).write_text("guest")
    first = api._client_version_for(tmp_path)
    script.write_text("const x=2", encoding="utf-8")
    second = api._client_version_for(tmp_path)
    html.write_text("<html>b</html>", encoding="utf-8")
    third = api._client_version_for(tmp_path)
    funding.write_text("const y=2")
    fourth = api._client_version_for(tmp_path)
    css.write_text("body{margin:1}")
    assert len({first, second, third, fourth, api._client_version_for(tmp_path)}) == 5


def test_guest_default_login_links_and_separate_revalidation():
    client = TestClient(api.app)
    anonymous = client.get("/")
    assert "아파트 실거래 비교" in anonymous.text and 'href="/login"' in anonymous.text
    assert "default-src 'self'" in anonymous.headers["content-security-policy"]
    assert anonymous.headers["vary"] == "Cookie"
    for path in ("/login", "/?invite=test", "/?listing=test"):
        assert 'id="authGate"' in client.get(path).text
    for extension in ("js", "css"):
        assert client.get("/assets/explore." + extension).status_code == 200
    client.cookies.set(api.auth.COOKIE, "expired")
    assert "authGate" not in client.get("/").text
    uid = api.db.user_create("guest-shell@example.test", "hash")
    api.db.session_create("member-shell-only", uid)
    client.cookies.set(api.auth.COOKIE, "member-shell-only")
    shell = client.get("/", headers={"If-None-Match": anonymous.headers["etag"]})
    assert shell.status_code == 200 and "authGate" in shell.text
    assert shell.headers["etag"] != anonymous.headers["etag"]
    assert "authGate" not in client.get("/explore").text
    client.cookies.clear()
    assert client.get("/api/listings/all").status_code == 401
