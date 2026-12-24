"""An offline Thinkific, Wistia and file host for tests that run the PHP downloader.

curl reaches it as an HTTPS proxy, so the code under test keeps its real URLs.
"""

from __future__ import annotations

import gzip
import json
import os
import socket
import ssl
import subprocess
import threading
import time
from pathlib import Path

PHP_DIR = Path(__file__).resolve().parents[1] / "thinkiplex" / "downloader" / "php"
SCHOOL, FILES = "school.example", "files.example"
WISTIA, PLAYER = "fast.wistia.com", "platform.thinkific.com"
API = f"{SCHOOL}/api/course_player/v2"
DRIVER = """<?php
require $argv[1] . '/include/file.functions.php';
require $argv[1] . '/include/downloader.functions.php';
require $argv[1] . '/include/wistia.downloader.php';
$course = json_decode(file_get_contents($argv[2]), true);
$p = ['host' => 'school.example'];
$cookiedata = 'cookie';
$clientdate = 'date';
$video_download_quality = '720p';
$FFMPEG_PRESENTATION_MERGE_FLAG = getenv('MERGE') === '1';
$pwd = $root_project_dir = getcwd();
$contentsdata = $course['contents'];
$download_stats = ['new_items' => [], 'skipped_items' => [], 'updated_items' => [], 'failed_items' => []];
init_course($course);
file_put_contents($argv[3], json_encode($download_stats));
"""


class Platform:
    """Serves `routes`: "host/path" to (status, body), or (status, body, "cut" or "slow").

    A route with a query ("host/path?a=b") answers only that query.
    "gzip" before those compresses the body, whether or not the client offered that.
    """

    def __init__(self, folder: Path, php: str) -> None:
        self.folder, self.php = folder, php
        self.course_dir = folder / "course"
        self.course_dir.mkdir(parents=True)
        self.cert, self.key = folder / "cert.pem", folder / "key.pem"
        names = ",".join(f"DNS:{name}" for name in (SCHOOL, FILES, WISTIA, PLAYER))
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj",
             "/CN=test", "-addext", f"subjectAltName={names}", "-keyout", str(self.key),
             "-out", str(self.cert)],
            check=True, capture_output=True,
        )  # fmt: skip
        self.routes: dict[str, tuple] = {}
        self.asked: list[str] = []
        self.cookies: set[str] = set()
        self.half_sent = threading.Event()
        self.contents: list[dict] = []
        self.chapter = "One"
        self.listener = socket.create_server(("127.0.0.1", 0))
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self) -> None:
        while True:
            try:
                conn, _ = self.listener.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn: socket.socket) -> None:
        try:
            with conn:
                host = _read_head(conn).split(" ")[1].split(":")[0]
                conn.sendall(b"HTTP/1.1 200 OK\r\n\r\n")
                context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                context.load_cert_chain(self.cert, self.key)
                with context.wrap_socket(conn, server_side=True) as tls:
                    head = _read_head(tls)
                    self.cookies |= {x[8:] for x in head.splitlines() if x.lower().startswith("cookie: ")}
                    self._answer(tls, host + head.split(" ")[1])
        except OSError:
            pass

    def _answer(self, tls: ssl.SSLSocket, url: str) -> None:
        path = url.split("?")[0]
        self.asked.append(path)
        status, body, *how = self.routes.get(url) or self.routes.get(path, (404, b"no such thing"))
        body = body if isinstance(body, bytes) else json.dumps(body).encode()
        extra = f"Location: {how.pop()[3:]}\r\n" if how and how[0].startswith("to:") else ""
        if how and how[0] == "gzip":
            body, extra = gzip.compress(body), "Content-Encoding: gzip\r\n"
            how.pop(0)
        tls.sendall(
            f"HTTP/1.1 {status} X\r\n{extra}Content-Length: {len(body)}\r\n"
            "Connection: close\r\n\r\n".encode()
        )
        if how:
            tls.sendall(body[: len(body) // 2])
            self.half_sent.set()
            if how[0] == "cut":
                return
            time.sleep(20)
        tls.sendall(body)

    def add(self, kind: str, number: int, answer: dict, *, updated: str = "day 1") -> dict:
        """Add one item to the only chapter. `answer` is what its API call returns."""
        path = {"Lesson": "lessons", "Pdf": "pdfs", "Download": "downloads", "Audio": "audio",
                "HtmlItem": "html_items", "Quiz": "quizzes", "Presentation": "presentations",
                "Multimedia": "iframes"}  # fmt: skip
        item = {"id": number, "name": f"{kind} {number}", "slug": f"item-{number}", "updated_at": updated,
                "contentable_type": kind, "contentable": number, "default_lesson_type_label": kind}  # fmt: skip
        self.contents.append(item)
        self.routes[f"{API}/{path[kind]}/{number}"] = (200, answer)
        return item

    def start(self, **env: str) -> subprocess.Popen:
        driver, course = self.folder / "driver.php", self.folder / "course.json"
        driver.write_text(DRIVER)
        ids = [item["id"] for item in self.contents]
        course.write_text(
            json.dumps({"chapters": [{"name": self.chapter, "content_ids": ids}], "contents": self.contents})
        )
        proxy = f"http://127.0.0.1:{self.listener.getsockname()[1]}"
        return subprocess.Popen(
            [self.php, "-d", f"curl.cainfo={self.cert}", "-d", "display_errors=1", str(driver),
             str(PHP_DIR), str(course), str(self.folder / "stats.json")],
            cwd=self.course_dir, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            env={"PATH": os.environ["PATH"], "https_proxy": proxy, **env},
        )  # fmt: skip

    def run_script(self, *args: str, **env: str) -> int:
        """Run the program itself, the way the container does. Returns its exit code."""
        proxy = f"http://127.0.0.1:{self.listener.getsockname()[1]}"
        session = {"CLIENT_DATE": "date", "COOKIE_DATA": "cookie", "VIDEO_DOWNLOAD_QUALITY": "720p"}
        done = subprocess.run(
            [self.php, "-d", f"curl.cainfo={self.cert}", "-d", "variables_order=EGPCS",
             str(PHP_DIR / "thinkidownloader3.php"), *args],
            cwd=self.course_dir, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=30,
            env={"PATH": os.environ["PATH"], "https_proxy": proxy, "TARGET_DIR": str(self.course_dir), **session, **env},
        )  # fmt: skip
        self.output = done.stdout
        return done.returncode

    def run(self, **env: str) -> dict:
        """One downloader run. Returns its summary lists."""
        proc = self.start(**env)
        self.output, _ = proc.communicate(timeout=30)
        assert proc.returncode == 0, self.output
        return json.loads((self.folder / "stats.json").read_text())

    def tracked(self) -> list[str]:
        path = self.course_dir / ".download_tracking"
        saved = json.loads(path.read_text()) if path.exists() else {}
        return sorted(entry["name"] for entry in saved.values())

    def files(self) -> dict[str, bytes]:
        """Every file by name, without the tracking file."""
        found = (path for path in self.course_dir.rglob("*") if path.is_file())
        return {path.name: path.read_bytes() for path in found if path.name != ".download_tracking"}


def _read_head(conn) -> str:
    head = b""
    while b"\r\n\r\n" not in head:
        chunk = conn.recv(4096)
        if not chunk:
            raise OSError("closed early")
        head += chunk
    return head.decode("latin-1")
