#!/usr/bin/env python3
"""Shared Zero-Flake Public HTTP Client (Pure Python 3 Stdlib).

Tries fast local `curl -sSfL` first; on macOS TLS/proxy transient drops (`FlClash`),
automatically fails over via serialized `ssh racknerd` (US direct, ~95ms).
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import threading
import time
from typing import Any, Mapping, Optional

try:
    import fcntl
except ImportError:
    fcntl = None  # type: ignore[assignment]

_SSH_LOCK = threading.Lock()
_SSH_LOCK_PATH = "/tmp/wish_racknerd_curl.lock"


def _build_curl_cmd(
    url: str,
    *,
    headers: Optional[Mapping[str, str]] = None,
    max_time_s: int = 20,
    method: str = "GET",
    stdin_body: bool = False,
) -> list[str]:
    cmd = ["curl", "-sSfL", "--max-time", str(int(max_time_s))]
    if method != "GET":
        cmd.extend(["-X", method])
    if headers:
        for k, v in headers.items():
            cmd.extend(["-H", f"{k}: {v}"])
    if stdin_body:
        cmd.extend(["--data-binary", "@-"])
    cmd.append(url)
    return cmd


def fetch_bytes(
    url: str,
    *,
    headers: Optional[Mapping[str, str]] = None,
    timeout: int = 20,
    max_local_timeout: int = 8,
    method: str = "GET",
    body: Optional[bytes] = None,
) -> bytes:
    """Fetch raw bytes from a public HTTP/HTTPS endpoint via curl + macOS RackNerd fallback."""
    t_local = min(int(timeout), int(max_local_timeout))
    local_cmd = _build_curl_cmd(
        url,
        headers=headers,
        max_time_s=t_local,
        method=method,
        stdin_body=body is not None,
    )
    last_err = ""
    for attempt in range(2):
        try:
            proc = subprocess.run(
                local_cmd,
                input=body,
                capture_output=True,
                timeout=t_local + 4,
            )
            if proc.returncode == 0 and (proc.stdout or method == "HEAD"):
                return proc.stdout
            err_msg = (proc.stderr or b"").decode("utf-8", errors="replace").strip()
            last_err = f"curl({proc.returncode}) {url}: {err_msg[:240]}"
        except subprocess.TimeoutExpired as exc:
            last_err = f"curl timeout({t_local}s) {url}: {exc}"
        if attempt == 0:
            time.sleep(0.2)

    if sys.platform == "darwin" and shutil.which("ssh"):
        remote_cmd = _build_curl_cmd(
            url,
            headers=headers,
            max_time_s=int(timeout),
            method=method,
            stdin_body=body is not None,
        )
        remote_cmd.insert(2, "--retry")
        remote_cmd.insert(3, "2")
        ssh_timeout = max(20, int(timeout) + 8)
        with _SSH_LOCK:
            lock_fd = None
            try:
                if fcntl is not None:
                    lock_fd = os.open(_SSH_LOCK_PATH, os.O_CREAT | os.O_RDWR, 0o600)
                    fcntl.flock(lock_fd, fcntl.LOCK_EX)
                for _ in range(2):
                    try:
                        rproc = subprocess.run(
                            [
                                "ssh",
                                "-o",
                                "ControlMaster=no",
                                "-o",
                                "ControlPath=none",
                                "-o",
                                "ConnectTimeout=5",
                                "-o",
                                "ServerAliveInterval=5",
                                "-o",
                                "ServerAliveCountMax=2",
                                "-o",
                                "BatchMode=yes",
                                "racknerd",
                                shlex.join(remote_cmd),
                            ],
                            input=body,
                            capture_output=True,
                            timeout=ssh_timeout,
                        )
                        if rproc.returncode == 0 and (rproc.stdout or method == "HEAD"):
                            return rproc.stdout
                        err_msg = (rproc.stderr or b"").decode("utf-8", errors="replace").strip()
                        last_err = f"ssh_curl({rproc.returncode}) {url}: {err_msg[:240]}"
                    except subprocess.TimeoutExpired as exc:
                        last_err = f"ssh timeout({ssh_timeout}s) {url}: {exc}"
            finally:
                if lock_fd is not None:
                    try:
                        if fcntl is not None:
                            fcntl.flock(lock_fd, fcntl.LOCK_UN)
                        os.close(lock_fd)
                    except OSError:
                        pass

    raise RuntimeError(last_err or f"HTTP fetch failed for {url}")


def fetch_text(
    url: str,
    *,
    headers: Optional[Mapping[str, str]] = None,
    timeout: int = 20,
    max_local_timeout: int = 8,
    encoding: str = "utf-8",
) -> str:
    """Fetch decoded text from a public URL."""
    raw = fetch_bytes(
        url,
        headers=headers,
        timeout=timeout,
        max_local_timeout=max_local_timeout,
    )
    return raw.decode(encoding, errors="replace")


def fetch_json(
    url: str,
    *,
    headers: Optional[Mapping[str, str]] = None,
    timeout: int = 20,
    max_local_timeout: int = 8,
) -> Any:
    """Fetch and parse JSON from a public URL."""
    return json.loads(
        fetch_text(
            url,
            headers=headers,
            timeout=timeout,
            max_local_timeout=max_local_timeout,
        )
    )


def post_json(
    url: str,
    payload: Any,
    *,
    headers: Optional[Mapping[str, str]] = None,
    timeout: int = 25,
    max_local_timeout: int = 10,
) -> Any:
    """POST JSON payload over stdin (--data-binary @-) and parse JSON response."""
    hdrs = {"Content-Type": "application/json", "Accept": "application/json"}
    if headers:
        hdrs.update(dict(headers))
    body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    raw = fetch_bytes(
        url,
        headers=hdrs,
        timeout=timeout,
        max_local_timeout=max_local_timeout,
        method="POST",
        body=body,
    )
    return json.loads(raw.decode("utf-8", errors="replace"))
