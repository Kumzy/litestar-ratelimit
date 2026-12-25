import os
import shutil
import socket
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path

import pytest


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
        return port


@pytest.fixture(scope="session")
def redis_url(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    """The Redis to test with. It may hold other data: use a prefix of your own and never flush it."""
    if url := os.environ.get("REDIS_URL"):
        yield url
        return
    executable = shutil.which("redis-server")
    if executable is None:
        pytest.skip("needs Redis: set REDIS_URL or install redis-server")

    port = free_port()
    log = tmp_path_factory.mktemp("redis") / "redis.log"
    options = f"--port {port} --bind 127.0.0.1 --appendonly no --logfile {log.name} --dir {log.parent}"
    with subprocess.Popen([executable, *options.split(" "), "--save", ""]) as server:  # noqa: S603
        try:
            _wait_until_ready(server, port, log)
            yield f"redis://127.0.0.1:{port}/0"
        finally:
            server.terminate()


def _wait_until_ready(server: subprocess.Popen[bytes], port: int, log: Path) -> None:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and server.poll() is None:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1) as sock:
                sock.sendall(b"PING\r\n")
                if sock.recv(16).startswith(b"+PONG"):
                    return
        except OSError:
            time.sleep(0.02)
    pytest.fail(f"redis-server did not start: {log.read_text() if log.exists() else 'no log'}")
