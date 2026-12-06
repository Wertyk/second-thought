"""Run make demo in a clean tracked-tree copy, then walk its API tour."""

import os
import signal
import socket
import subprocess
from contextlib import suppress
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep

import httpx

from scripts.demo_tour import Timeline, check, read, replay_problems, walk_tour

ROOT = Path(__file__).resolve().parents[1]
DEMO_URL = "http://127.0.0.1:8080"


def copy_tracked_tree(destination: Path) -> None:
    tracked = subprocess.check_output(
        ("git", "ls-files", "-z", "--", "."),  # noqa: S607
        cwd=ROOT,
    )
    # Include newly recorded fixtures during development before they enter the index.
    new_fixtures = subprocess.check_output(
        ("git", "ls-files", "-z", "--others", "--exclude-standard", "--", "data/fixtures"),  # noqa: S607
        cwd=ROOT,
    )
    for name in filter(None, (tracked + new_fixtures).split(b"\0")):
        path = Path(os.fsdecode(name))
        if (
            path.parts[0] == "var"
            or path.parts[:2] == ("eval", "_vendor")
            or path.name == ".env"
            or (path.name.startswith(".env.") and path.name != ".env.example")
        ):
            continue
        source = ROOT / path
        if not source.is_file():
            continue
        target = destination / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(source.read_bytes())
        target.chmod(source.stat().st_mode)


def _wait_for_ready(client: httpx.Client, server: subprocess.Popen[bytes]) -> None:
    deadline = monotonic() + 180
    while monotonic() < deadline:
        if server.poll() is not None:
            raise RuntimeError(f"make demo exited during startup (status {server.returncode})")
        try:
            if client.get("/readyz", timeout=1).status_code == httpx.codes.OK:
                return
        except httpx.NetworkError, httpx.TimeoutException:
            pass
        sleep(0.2)
    raise RuntimeError("make demo did not become ready in 180 seconds")


def _stop(server: subprocess.Popen[bytes]) -> None:
    with suppress(ProcessLookupError):
        os.killpg(server.pid, signal.SIGTERM)
    try:
        server.wait(timeout=10)
    except subprocess.TimeoutExpired:
        os.killpg(server.pid, signal.SIGKILL)
        server.wait()


def main() -> None:
    start = monotonic()
    work_dir = ROOT / "var"
    work_dir.mkdir(exist_ok=True)
    with (
        TemporaryDirectory(prefix="demo-check-", dir=work_dir) as temporary,
        socket.socket() as guard,
    ):
        directory = Path(temporary)
        checkout = directory / "checkout"
        copy_tracked_tree(checkout)
        guard.bind(("127.0.0.1", 0))
        env = {
            key: value
            for key, value in os.environ.items()
            if key in {"PATH", "HOME", "LANG", "TMPDIR", "UV_CACHE_DIR", "UV_PYTHON_INSTALL_DIR"}
        }
        env["OLLAMA_HOST"] = f"http://127.0.0.1:{guard.getsockname()[1]}"
        log_file = directory / "demo.log"
        with (
            log_file.open("wb") as log,
            httpx.Client(base_url=DEMO_URL, trust_env=False, timeout=30) as client,
        ):
            with socket.socket() as demo_port:
                check(demo_port.connect_ex(("127.0.0.1", 8080)) != 0, "Port 8080 is already in use")
            server = subprocess.Popen(
                ("make", "demo"),  # noqa: S607
                cwd=checkout,
                env=env,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
            try:
                _wait_for_ready(client, server)
                check('id="root"' in client.get("/").text, "The built SPA was not served")
                walk_tour(client, read(client.get("/video/timeline.json"), Timeline))
            finally:
                _stop(server)
                problems = replay_problems(log_file.read_text(encoding="utf-8").splitlines())
                check(not problems, "Replay failures in clean demo:\n" + "\n".join(problems))

    print(f"Clean-clone API tour passed in {monotonic() - start:.2f}s with 0 replay misses.")


if __name__ == "__main__":
    main()
