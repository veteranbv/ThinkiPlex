"""The PHP downloader's requests: who gets the session headers, and certificate checks.

Runs the real PHP functions against a loopback HTTPS server. "localhost" plays
the course site and "127.0.0.1" plays any other host.
"""

from __future__ import annotations

import http.server
import json
import os
import shutil
import ssl
import subprocess
import threading
from pathlib import Path

import pytest

PHP_DIR = Path(__file__).resolve().parents[2] / "thinkiplex" / "downloader" / "php"
COOKIE = "_session=test-cookie"
CLIENT_DATE = "test-client-date"
DRIVER = """<?php
require $argv[1] . '/include/file.functions.php';
require $argv[1] . '/include/downloader.functions.php';
$p = json_decode($argv[2], true);
$cookiedata = %s;
$clientdate = %s;
echo json_encode(call_user_func_array($argv[3], json_decode($argv[4], true)));
"""


@pytest.fixture(scope="session")
def php() -> str:
    found = shutil.which("php")
    if found is None:
        if os.environ.get("CI"):
            pytest.fail("CI must have php, or these checks never run")
        pytest.skip("needs php with curl and mbstring")
    return found


class Site:
    """HTTPS server on both names. Records what each request carried."""

    def __init__(self, folder: Path, names: str = "DNS:localhost,IP:127.0.0.1") -> None:
        self.cert, key = folder / "cert.pem", folder / "key.pem"
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2",
             "-subj", "/CN=test", "-addext", f"subjectAltName={names}",
             "-keyout", str(key), "-out", str(self.cert)],
            check=True, capture_output=True,
        )  # fmt: skip
        self.seen: list[tuple[str, str, bool, bool]] = []
        self.redirects: dict[str, str] = {}
        site = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:
                pass

            def do_GET(self) -> None:
                site.seen.append((
                    self.headers["host"].split(":")[0],
                    self.path,
                    self.headers.get("cookie") == COOKIE,
                    self.headers.get("x-thinkific-client-date") == CLIENT_DATE,
                ))
                target = site.redirects.get(self.path)
                body = b"moved elsewhere, ignore this body" if target else b"media"
                self.send_response(302 if target else 200)
                if target:
                    self.send_header("Location", target)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(self.cert, key)
        # Handshake in the request thread, so a refused certificate cannot stop the server.
        self.server.socket = context.wrap_socket(
            self.server.socket, server_side=True, do_handshake_on_connect=False
        )
        self.server.handle_error = lambda *args: None
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        port = self.server.server_port
        self.course, self.other = f"https://localhost:{port}", f"https://127.0.0.1:{port}"


@pytest.fixture
def site(tmp_path, request):
    folder = tmp_path / "site"
    folder.mkdir()
    running = Site(folder, *([request.param] if hasattr(request, "param") else []))
    yield running
    running.server.shutdown()
    running.server.server_close()


@pytest.fixture
def call(php, tmp_path):
    def run(function: str, *args, cert: Path | None = None, course: str | None = "localhost"):
        driver = tmp_path / "driver.php"
        driver.write_text(DRIVER % (json.dumps(COOKIE), json.dumps(CLIENT_DATE)))
        trust = ["-d", f"curl.cainfo={cert}", "-d", f"openssl.cafile={cert}"] if cert else []
        host = {"host": course} if course else {}
        done = subprocess.run(
            [php, *trust, str(driver), str(PHP_DIR), json.dumps(host), function, json.dumps(args)],
            cwd=tmp_path, capture_output=True, text=True, timeout=30,
            env={"PATH": os.environ["PATH"], "no_proxy": "*"},
        )  # fmt: skip
        assert done.returncode == 0, done.stdout + done.stderr
        return done.stdout

    return run


def test_course_site_gets_the_session(call, site):
    assert call("query", f"{site.course}/api", cert=site.cert) == '"media"'
    assert site.seen == [("localhost", "/api", True, True)]


def test_linked_file_on_another_host_gets_no_session(call, site, tmp_path):
    call("downloadFileChunked", f"{site.other}/talk.mp3", "talk.mp3", cert=site.cert)
    assert site.seen == [("127.0.0.1", "/talk.mp3", False, False)]
    assert (tmp_path / "talk.mp3").read_bytes() == b"media"


def test_file_on_the_course_site_still_gets_the_session(call, site, tmp_path):
    call("downloadFileChunked", f"{site.course}/notes.pdf", "notes.pdf", cert=site.cert)
    assert site.seen == [("localhost", "/notes.pdf", True, True)]
    assert (tmp_path / "notes.pdf").read_bytes() == b"media"


@pytest.mark.parametrize("function", ["query", "downloadFileChunked"])
def test_redirect_to_another_host_drops_the_session(call, site, tmp_path, function):
    site.redirects["/file"] = f"{site.other}/signed"
    args = [f"{site.course}/file"] + (["file.bin"] if function != "query" else [])
    out = call(function, *args, cert=site.cert)
    assert site.seen == [("localhost", "/file", True, True), ("127.0.0.1", "/signed", False, False)]
    if function == "query":
        assert out == '"media"'
    else:
        assert (tmp_path / "file.bin").read_bytes() == b"media"


def test_native_video_sends_the_session_only_to_the_course_site(call, site, tmp_path):
    site.redirects["/video"] = f"{site.other}/stored.mp4?filename=stored.mp4"
    call("fdownload", f"{site.course}/video", "lesson", cert=site.cert)
    assert [seen[0:1] + seen[2:] for seen in site.seen] == [
        ("localhost", True, True),
        ("127.0.0.1", False, False),
    ]
    assert (tmp_path / "lesson.mp4").read_bytes() == b"media"


@pytest.mark.parametrize("function", ["query", "fdownload", "downloadFileChunked"])
def test_untrusted_certificate_gets_no_request(call, site, function):
    site.redirects["/x"] = f"{site.course}/y.mp4?a=b"
    call(function, f"{site.course}/x", *(["x.bin"] if function != "query" else []))
    assert site.seen == []


@pytest.mark.parametrize("site", ["DNS:other.example"], indirect=True)
@pytest.mark.parametrize("function", ["query", "fdownload", "downloadFileChunked"])
def test_certificate_for_another_name_gets_no_request(call, site, function):
    site.redirects["/x"] = f"{site.course}/y.mp4?a=b"
    call(function, f"{site.course}/x", *(["x.bin"] if function != "query" else []), cert=site.cert)
    assert site.seen == []


def test_redirect_cannot_read_a_local_file(call, site, tmp_path):
    (tmp_path / "private.txt").write_text("local secret")
    site.redirects["/file"] = f"file://{tmp_path}/private.txt"
    assert "local secret" not in call("query", f"{site.course}/file", cert=site.cert)


def test_redirect_loop_ends(call, site):
    site.redirects["/loop"] = f"{site.course}/loop"
    call("query", f"{site.course}/loop", cert=site.cert)
    assert 1 < len(site.seen) <= 20


@pytest.mark.parametrize(
    ("url", "allowed"),
    [
        ("https://school.example/api", True),
        ("https://SCHOOL.example/api", True),
        ("https://platform.thinkific.com/videoproxy/v1/play/abc", True),
        ("http://school.example/api", False),
        ("https://school.example.other.example/api", False),
        ("https://other.example/school.example", False),
        ("https://school.example@other.example/", False),
        ("https://other.example@school.example/", False),
        ("https://other.example\\@school.example/", False),
        ("https://cdn.thinkific.com/file", False),
        ("//school.example/api", False),
        ("not a url", False),
    ],
)
def test_which_urls_belong_to_the_session(call, url, allowed):
    headers = json.loads(call("session_headers", url, course="School.example"))
    assert bool(headers) is allowed


def test_no_course_site_means_no_session(call):
    assert json.loads(call("session_headers", "https:///api", course=None)) == []
