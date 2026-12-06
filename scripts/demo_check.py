"""Run make demo in a clean tracked-tree copy, then walk its API tour."""

import os
import shutil
import signal
import socket
import subprocess
import tarfile
from contextlib import suppress
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep

import httpx

from scripts.demo_tour import Timeline, check, read, replay_problems, walk_tour
from second_thought.infrastructure.llm.recording import check_replay_manifest

ROOT = Path(__file__).resolve().parents[1]
DEMO_URL = "http://127.0.0.1:8080"


def copy_tracked_tree(destination: Path) -> None:
    revision = os.environ.get("DEMO_CHECK_TREE", "HEAD")
    tree = subprocess.check_output(  # noqa: S603
        ("git", "rev-parse", "--verify", "--end-of-options", f"{revision}^{{tree}}"),  # noqa: S607
        cwd=ROOT,
        text=True,
    ).strip()
    archive = subprocess.check_output(  # noqa: S603
        ("git", "archive", "--format=tar", tree, "--", "."),  # noqa: S607
        cwd=ROOT,
    )
    with tarfile.open(fileobj=BytesIO(archive)) as files:
        files.extractall(
            destination,
            members=(member for member in files if _include(Path(member.name))),
            filter="data",
        )


def copy_demo_worktree(destination: Path) -> None:
    """Make an isolated demo checkout for reviewing an uncommitted patch."""
    roots = (
        "src",
        "frontend",
        "data",
        "eval/results",
        "pyproject.toml",
        "uv.lock",
        ".python-version",
        "Makefile",
        "README.md",
        "LICENSE",
    )
    files = subprocess.check_output(  # noqa: S603
        ("git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", *roots),  # noqa: S607
        cwd=ROOT,
    )
    for name in set(os.fsdecode(files).split("\0")) - {""}:
        path = Path(name)
        source = ROOT / path
        if _include(path) and source.is_file():
            target = destination / path
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)


def _include(path: Path) -> bool:
    return (
        path.parts[0] != "var"
        and path.parts[:2] != ("eval", "_vendor")
        and path.name != ".env"
        and (not path.name.startswith(".env.") or path.name == ".env.example")
    )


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
        if os.environ.get("DEMO_CHECK_WORKTREE") == "1":
            copy_demo_worktree(checkout)
        else:
            copy_tracked_tree(checkout)
        try:
            check_replay_manifest(checkout / "data/fixtures")
        except (OSError, ValueError) as error:
            raise SystemExit(f"Clean-demo fixture validation failed. {error}") from None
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
