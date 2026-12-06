"""Run async adapters on one loop for the lifetime of a synchronous runtime."""

import asyncio
from collections.abc import Coroutine
from threading import Event, Lock, Thread
from typing import Any


class ModelLoop:
    def __init__(self) -> None:
        self._lock = Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: Thread | None = None
        self._closed = False
        self._stop = asyncio.Event()

    def start(self) -> None:
        with self._lock:
            self._start()

    def _start(self) -> asyncio.AbstractEventLoop:
        if self._closed:
            raise RuntimeError("The runtime model loop is closed")
        if self._loop is None:
            ready = Event()

            async def serve() -> None:
                self._loop = asyncio.get_running_loop()
                ready.set()
                await self._stop.wait()

            def run() -> None:
                with asyncio.Runner() as runner:
                    runner.run(serve())

            self._thread = Thread(target=run, name="second-thought-models", daemon=True)
            self._thread.start()
            ready.wait()
        if self._loop is None:
            raise RuntimeError("The runtime model loop did not start")
        return self._loop

    def run[T](self, call: Coroutine[Any, Any, T]) -> T:
        with self._lock:
            if self._closed:
                call.close()
                raise RuntimeError("The runtime model loop is closed")
            future = asyncio.run_coroutine_threadsafe(call, self._start())
        return future.result()

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            if self._loop is not None:
                self._loop.call_soon_threadsafe(self._stop.set)
        if self._thread is not None:
            self._thread.join()
