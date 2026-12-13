"""Child-process lifecycle and run interruption handling."""

from __future__ import annotations

import os
import signal
import subprocess
import threading
import time
from collections.abc import Callable
from typing import Any


class RunInterrupted(Exception):
    def __init__(self, reason: str = "user_interrupt") -> None:
        super().__init__(reason)
        self.reason = reason


_active_processes: set[subprocess.Popen[str]] = set()
_process_lock = threading.RLock()


def _stop_process(process: subprocess.Popen[str], *, grace_s: float = 0.5) -> None:
    if process.poll() is not None:
        return
    try:
        if os.name == "nt":
            try:
                process.send_signal(getattr(signal, "CTRL_BREAK_EVENT", signal.SIGTERM))
            except (OSError, ValueError):
                process.terminate()
        else:
            os.killpg(process.pid, signal.SIGTERM)
    except (OSError, ProcessLookupError):
        try:
            process.terminate()
        except OSError:
            pass
    deadline = time.monotonic() + grace_s
    while process.poll() is None and time.monotonic() < deadline:
        time.sleep(0.02)
    if process.poll() is None:
        try:
            if os.name == "nt":
                process.kill()
            else:
                os.killpg(process.pid, signal.SIGKILL)
        except (OSError, ProcessLookupError):
            try:
                process.kill()
            except OSError:
                pass


def stop_active_processes() -> None:
    with _process_lock:
        processes = tuple(_active_processes)
    for process in processes:
        _stop_process(process)


def run_command(args: list[str], *, timeout: float, capture_output: bool = True,
                text: bool = True) -> subprocess.CompletedProcess[str]:
    """Run one child in its own process group so an interrupt can stop it."""
    kwargs: dict[str, Any] = {
        "stdout": subprocess.PIPE if capture_output else None,
        "stderr": subprocess.PIPE if capture_output else None,
        "text": text,
    }
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        kwargs["start_new_session"] = True
    process = subprocess.Popen(args, **kwargs)
    with _process_lock:
        _active_processes.add(process)
    try:
        stdout, stderr = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        _stop_process(process)
        stdout, stderr = process.communicate()
        raise subprocess.TimeoutExpired(args, timeout, output=stdout, stderr=stderr) from exc
    except BaseException:
        _stop_process(process)
        try:
            process.communicate(timeout=2)
        except (subprocess.TimeoutExpired, OSError):
            pass
        raise
    finally:
        with _process_lock:
            _active_processes.discard(process)
    return subprocess.CompletedProcess(args, process.returncode, stdout, stderr)


def run_command_stream(args: list[str], *, timeout: float,
                       on_stdout_line: Callable[[str], bool | None] | None = None
                       ) -> tuple[subprocess.CompletedProcess[str], bool, bool]:
    """Capture output while exposing stdout lines; callback True stops the process."""
    kwargs: dict[str, Any] = {"stdout": subprocess.PIPE, "stderr": subprocess.PIPE, "text": True,
                              "bufsize": 1}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        kwargs["start_new_session"] = True
    process = subprocess.Popen(args, **kwargs)
    with _process_lock:
        _active_processes.add(process)
    stdout_parts: list[str] = []
    stderr_parts: list[str] = []
    stop_requested = threading.Event()

    def read(pipe: Any, parts: list[str], callback: bool = False) -> None:
        try:
            for line in iter(pipe.readline, ""):
                parts.append(line)
                if callback and on_stdout_line:
                    try:
                        if on_stdout_line(line):
                            stop_requested.set()
                    except Exception:
                        continue
        finally:
            pipe.close()

    stdout_thread = threading.Thread(target=read, args=(process.stdout, stdout_parts, True), daemon=True)
    stderr_thread = threading.Thread(target=read, args=(process.stderr, stderr_parts), daemon=True)
    stdout_thread.start()
    stderr_thread.start()
    timed_out = False
    stopped = False
    deadline = time.monotonic() + timeout
    try:
        while process.poll() is None:
            if stop_requested.is_set():
                stopped = True
                _stop_process(process)
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                timed_out = True
                _stop_process(process)
                break
            time.sleep(min(0.02, remaining))
        process.wait()
    except BaseException:
        _stop_process(process)
        raise
    finally:
        stdout_thread.join(timeout=2)
        stderr_thread.join(timeout=2)
        with _process_lock:
            _active_processes.discard(process)
    completed = subprocess.CompletedProcess(args, process.returncode,
                                            "".join(stdout_parts), "".join(stderr_parts))
    return completed, timed_out, stopped


class InterruptController:
    """Install temporary SIGINT/SIGTERM handlers for one manual run."""

    def __init__(self) -> None:
        self._previous: dict[int, Any] = {}
        self._count = 0
        self.writing = False

    def _handle(self, signum: int, frame: Any) -> None:
        self._count += 1
        if self._count > 1:
            os._exit(5)
        stop_active_processes()
        raise RunInterrupted("user_interrupt")

    def __enter__(self) -> "InterruptController":
        for signum in (signal.SIGINT, signal.SIGTERM):
            try:
                self._previous[signum] = signal.getsignal(signum)
                signal.signal(signum, self._handle)
            except (ValueError, OSError):
                # Signal hooks can only be installed from the main thread.
                continue
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        for signum, handler in self._previous.items():
            try:
                signal.signal(signum, handler)
            except (ValueError, OSError):
                pass
