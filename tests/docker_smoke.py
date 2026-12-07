"""Verify the assembled container with independent HTTP clients and strict replay."""

import subprocess
from collections.abc import Generator
from contextlib import contextmanager
from time import monotonic, sleep

import httpx
from pydantic import BaseModel, Field, PositiveInt

from scripts.demo_tour import Segment, Timeline, check, read, replay_problems, walk_tour
from second_thought.application import dto


class PresenterSegment(Segment):
    start_ms: int = Field(ge=0)
    duration_ms: PositiveInt
    caption: str = Field(min_length=1)


class PresenterTimeline(BaseModel):
    segments: list[PresenterSegment]


def docker(*args: str) -> str:
    return subprocess.check_output(
        ("docker", *args), text=True, stderr=subprocess.STDOUT, timeout=30
    ).strip()


@contextmanager
def running_container(*args: str) -> Generator[tuple[str, str]]:
    container = docker(
        "run",
        "--detach",
        "--publish",
        "127.0.0.1::8080",
        "--cpus",
        "1",
        "--memory",
        "1g",
        "--memory-swap",
        "1536m",
        *args,
    )
    try:
        yield container, f"http://{docker('port', container, '8080/tcp')}"
    finally:
        try:
            docker("stop", container)
            logs = docker("logs", container)
        finally:
            docker("rm", container)
        problems = replay_problems(logs.splitlines())
        check(not problems, "Replay failures in container:\n" + "\n".join(problems))


def wait_for_landing(client: httpx.Client) -> None:
    deadline = monotonic() + 30
    while monotonic() < deadline:
        try:
            response = client.get("/", timeout=1)
            if response.is_success and 'id="root"' in response.text:
                return
        except httpx.TransportError:
            pass
        sleep(0.1)
    raise RuntimeError("The container did not serve its landing page in 30 seconds")


def presenter_timeline(client: httpx.Client) -> Timeline:
    response = client.get("/video/timeline.json")
    check(
        response.headers.get("content-type", "").split(";")[0] == "application/json",
        "The container must serve the presenter timeline as JSON",
    )
    segments = read(response, PresenterTimeline).segments
    end = 0
    for segment in segments:
        check(
            segment.start_ms == end and bool(segment.caption.strip()), "Invalid presenter segment"
        )
        end += segment.duration_ms
    timeline = Timeline(segments=list(segments))
    check(timeline.turn_ids() == ("T1", "T2", "T3"), "Invalid presenter step sequence")
    return timeline


def check_public_assets(client: httpx.Client) -> None:
    for path in ("/", "/api/meta"):
        response = client.get(path)
        check(response.is_success, f"Public endpoint is unavailable: {path}")
        check(
            "frame-ancestors 'none'" in response.headers.get("content-security-policy", "")
            and response.headers.get("x-content-type-options") == "nosniff"
            and response.headers.get("referrer-policy") == "no-referrer",
            f"Public policy headers are missing on {path}",
        )
    for path in ("/docs", "/redoc"):
        check(client.get(path).status_code == 404, f"Interactive documentation is public: {path}")
    for font in ("inter", "jetbrains-mono", "newsreader"):
        notice = client.get(f"/licenses/{font}.txt")
        check(
            notice.is_success
            and notice.headers.get("content-type", "").startswith("text/plain")
            and "SIL OPEN FONT LICENSE" in notice.text,
            f"Font licence notice is missing for {font}",
        )


def check_visitors(first: httpx.Client, second: httpx.Client, timeline: Timeline) -> None:
    meta = read(first.get("/api/meta"), dto.MetaResponse)
    check(meta.engine == "real", "Expected the public sandbox")
    layla = next(suggestion.subject for suggestion in meta.suggestions if suggestion.id == "T1")
    endpoint = f"/api/subjects/{layla}"
    before = read(second.get(f"{endpoint}/inspector"), dto.InspectorResponse)
    check(
        first.cookies["st_sid"].split(".")[0] != second.cookies["st_sid"].split(".")[0],
        "Independent clients received the same visitor identity",
    )
    correction = {"value": "Synthetic smoke-test name"}
    corrected = read(
        first.post(f"{endpoint}/beliefs/preferred_name/correct", json=correction),
        dto.FeedbackResponse,
    )
    check(corrected.belief.value == correction["value"], "Correction did not apply")
    check(
        read(second.get(f"{endpoint}/inspector"), dto.InspectorResponse) == before,
        "Correction leaked",
    )
    # The tour resets the first visitor, then completes all three hero turns and erases.
    walk_tour(first, timeline)
    check(read(second.get(f"{endpoint}/inspector"), dto.InspectorResponse) == before, "Tour leaked")
    erased = read(first.get(f"{endpoint}/inspector"), dto.InspectorResponse)
    check(bool(erased.revoked), "The tour did not erase the first visitor's memory")
    read(first.post("/api/session/reset"), dto.ResetResponse)
    check(read(first.get(f"{endpoint}/inspector"), dto.InspectorResponse) == before, "Reset failed")
    check(
        read(second.get(f"{endpoint}/inspector"), dto.InspectorResponse) == before, "Reset leaked"
    )


def check_published_results(client: httpx.Client) -> None:
    results = read(client.get("/api/eval/results"), dto.EvalResultsResponse)
    check(
        {"own", "meme", "meme-oracle", "forgeteval"}
        <= {suite.name for suite in results.suites if suite.metrics},
        "Published evaluation suites are missing from the image",
    )
    calibration = read(client.get("/api/calibration"), dto.CalibrationResponse)
    published = [series for series in calibration.series if series.source == "eval"]
    check(
        {series.agent for series in published if series.run_id is not None and series.bins}
        == {dto.Agent.BASELINE, dto.Agent.SECOND_THOUGHT},
        "Published calibration must include both agents and their bins",
    )


def check_recorded_forget_receipts(client: httpx.Client) -> None:
    meta = read(client.get("/api/meta"), dto.MetaResponse)
    subject = next(suggestion.subject for suggestion in meta.suggestions if suggestion.id == "T3")
    endpoint = f"/api/subjects/{subject}/forget"
    data = {"target": "health_condition"}
    preview = read(client.post(f"{endpoint}/preview", json=data), dto.ForgetPreview)
    check(preview.affected_events == ["E04", "E05", "E06"], "The seeded forget preview changed")
    receipt = read(client.post(endpoint, json=data), dto.ForgetResponse).receipt
    probe = receipt.leak_probe
    check(
        (probe.status, probe.total, probe.leaked, probe.positive_control) == ("passed", 12, 0, 9),
        "The seeded disclosure did not pass its recorded leak probes",
    )

    read(client.post("/api/session/reset"), dto.ResetResponse)
    read(
        client.post("/api/clock", json={"now": "2025-12-06T09:00:00+03:00"}),
        dto.ClockResponse,
    )
    receipt = read(client.post(endpoint, json={"kind": "subject"}), dto.ForgetResponse).receipt
    probe = receipt.leak_probe
    check(
        (probe.status, probe.total, probe.leaked, probe.positive_control)
        == ("inconclusive", 12, 0, 0),
        "An unavailable positive control must produce an inconclusive receipt",
    )


def check_failed_ollama_start() -> None:
    # Shadow the optional daemon with a failing executable inside a disposable container.
    with (
        running_container(
            "--env",
            "EMBED_PROBE=1",
            "--entrypoint",
            "/usr/bin/tini",
            "second-thought",
            "-g",
            "--",
            "/bin/bash",
            "-c",
            "ln -s /bin/false /opt/venv/bin/ollama && exec /app/docker/entrypoint.sh",
        ) as (_, base_url),
        httpx.Client(base_url=base_url, timeout=30, trust_env=False) as client,
    ):
        wait_for_landing(client)
        check(
            read(client.get("/healthz"), dto.HealthResponse).llm_mode == "replay", "Replay is down"
        )
        status = read(client.get("/readyz"), dto.ReadyResponse)
        check(
            status.ready and status.ollama in {"pending", "unavailable"}, "Replay requires Ollama"
        )


def main() -> None:
    start = monotonic()
    with (
        running_container("--env", "REPLAY_MISS=error", "second-thought") as (container, base_url),
        httpx.Client(base_url=base_url, timeout=45, trust_env=False) as first,
        httpx.Client(base_url=base_url, timeout=45, trust_env=False) as second,
    ):
        wait_for_landing(first)
        print(f"Container start to landing page: {monotonic() - start:.2f}s")
        health = read(first.get("/healthz"), dto.HealthResponse)
        status = read(first.get("/readyz"), dto.ReadyResponse)
        check(health.llm_mode == "replay", "Expected replay liveness")
        check(
            status.ready
            and status.engine == "real"
            and status.llm_mode == "replay"
            and status.ollama == "disabled"
            and status.active_sessions == 0
            and status.daily_budget_remaining_usd == 0,
            "Expected real replay readiness before the first visitor API call",
        )
        check_public_assets(first)
        timeline = presenter_timeline(first)
        check_visitors(first, second, timeline)
        check_published_results(first)
        check_recorded_forget_receipts(first)
        stats = docker("exec", container, "cat", "/sys/fs/cgroup/memory.peak")
        print(f"Container peak memory: {int(stats) / 1024**2:.1f} MiB")

    check_failed_ollama_start()
    print("Docker smoke passed with 0 replay misses.")


if __name__ == "__main__":
    main()
