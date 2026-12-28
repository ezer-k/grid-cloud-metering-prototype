"""Local inference, trusted Python functions and simulated leases."""
import json
import math
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

from .ids import new_id
from .metering import modeled_energy

ROOT = Path(__file__).resolve().parents[2]


def reap(proc, deadline):
    """Collect this child's exit status and CPU usage on Linux and macOS."""
    while True:
        pid, status, usage = os.wait4(proc.pid, os.WNOHANG)
        if pid:
            proc.returncode = os.waitstatus_to_exitcode(status)
            return usage.ru_utime + usage.ru_stime, False
        if time.monotonic() >= deadline:
            os.killpg(proc.pid, signal.SIGKILL)
            _, status, usage = os.wait4(proc.pid, 0)
            proc.returncode = os.waitstatus_to_exitcode(status)
            return usage.ru_utime + usage.ru_stime, True
        time.sleep(0.01)


def metrics(start, cpu, end=None):
    wall = (time.monotonic() if end is None else end) - start
    return {"wall_seconds": round(wall, 6), "cpu_seconds": round(cpu, 6),
            **modeled_energy(wall, cpu)}


class ModelExecutor:
    def __init__(self, store, port=None, threads=3):
        self.store, self.port, self.threads = store, port, threads

    def query(self, customer_id, prompt, max_tokens=64):
        subject_id = new_id("inference")
        binary = os.getenv("LLAMA_SERVER", ROOT / "llama-b12994/llama-server")
        model = os.getenv("MODEL_PATH", ROOT / "models/qwen2.5-0.5b-instruct-q4_k_m.gguf")
        # Commit the start before executing any work.
        self.store.append("inference.started", customer_id=customer_id, subject_id=subject_id,
                          data={"model": Path(model).name})
        start = time.monotonic()
        ready_at = None
        proc, cpu = None, 0.0
        data = {"model": Path(model).name, "prompt": prompt}
        usage = {}
        try:
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", self.port or 0))
                port = sock.getsockname()[1]
            url = f"http://127.0.0.1:{port}"
            proc = subprocess.Popen(
                [binary, "-m", model, "-c", "2048", "-t", str(self.threads), "-ngl", "0",
                 "--host", "127.0.0.1", "--port", str(port), "--no-webui"],
                start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            while True:
                # Observe exit without reaping the child before collecting its CPU time.
                if os.waitid(os.P_PID, proc.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT):
                    raise RuntimeError("Model server exited during startup")
                try:
                    with urllib.request.urlopen(url + "/health", timeout=2):
                        ready_at = time.monotonic()
                        break
                except OSError:
                    if time.monotonic() - start > 120:
                        raise TimeoutError("Model startup timed out")
                    time.sleep(0.1)
            body = {"messages": [{"role": "user", "content": prompt}],
                    "max_tokens": max_tokens, "temperature": 0.0}
            req = urllib.request.Request(url + "/v1/chat/completions", json.dumps(body).encode(),
                                         {"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=300) as response:
                payload = json.load(response)
            data["answer"] = payload["choices"][0]["message"]["content"]
            usage = {k: payload["usage"][k] for k in
                     ("prompt_tokens", "completion_tokens", "total_tokens")}
        except Exception as exc:
            data["error"] = str(exc)
        finally:
            shutdown_start = time.monotonic()
            if proc is not None:
                try:
                    os.kill(proc.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                cpu, _ = reap(proc, time.monotonic() + 5)
            end = time.monotonic()
        # Keep whole-process CPU and energy; split elapsed time by phase.
        total = metrics(start, cpu, end)
        total["startup_wall_seconds"] = round((ready_at if ready_at is not None else shutdown_start) - start, 6)
        total["inference_wall_seconds"] = round(shutdown_start - ready_at, 6) if ready_at is not None else 0.0
        total["shutdown_wall_seconds"] = round(end - shutdown_start, 6)
        kind = "inference.failed" if "error" in data else "inference.completed"
        return self.store.append(kind, event_id=new_id("event"), customer_id=customer_id, subject_id=subject_id,
                                 data=data, metrics=total | usage)


# Keep handler logs separate from its JSON return value.
WRAPPER = """
import json, sys
req = json.load(sys.stdin)
ns = {}
exec(req['code'], ns)
result = ns['handler'](req['input'])
with open(sys.argv[1], 'w') as f:
    json.dump(result, f)
"""


class FunctionExecutor:
    def __init__(self, store):
        self.store = store

    def run(self, customer_id, code, input_data=None, timeout_seconds=120):
        subject_id = new_id("function_run")
        self.store.append("function.started", customer_id=customer_id, subject_id=subject_id)
        start = time.monotonic()
        with tempfile.TemporaryDirectory() as directory, tempfile.TemporaryFile() as log:
            result = Path(directory) / "result.json"
            with tempfile.TemporaryFile() as source:
                source.write(json.dumps({"code": code, "input": input_data}).encode())
                source.seek(0)
                proc = subprocess.Popen([sys.executable, "-c", WRAPPER, str(result)],
                                        stdin=source, stdout=log, stderr=subprocess.STDOUT,
                                        start_new_session=True)
                cpu, expired = reap(proc, start + timeout_seconds)
            log.seek(max(0, log.tell() - 2000))
            data = {"code": code, "input": input_data, "log": log.read().decode(errors="replace"),
                    "output": None}
            failed = expired or proc.returncode != 0
            if not failed:
                try:
                    data["output"] = json.loads(result.read_text())
                except (OSError, ValueError) as exc:
                    data["error"] = str(exc)
                    failed = True
        return self.store.append("function.failed" if failed else "function.completed", event_id=new_id("event"), customer_id=customer_id,
                                 subject_id=subject_id, data=data,
                                 metrics=metrics(start, cpu) | {"exit_code": proc.returncode,
                                                               "timed_out": expired})


class PodExecutor:
    def __init__(self, store):
        self.store = store

    def lease(self, customer_id, seconds=3.0, image="python:3.14-slim"):
        if not math.isfinite(seconds) or seconds < 0:
            raise ValueError("Lease duration must be finite and nonnegative")
        fields = {"customer_id": customer_id, "subject_id": new_id("pod"),
                  "metadata": {"simulated": True}}
        leased = self.store.append("pod.leased", event_id=new_id("event"), **fields,
                                   data={"image": image, "requested_seconds": seconds})
        start = time.monotonic()
        try:
            time.sleep(seconds)
        finally:
            measured = metrics(start, 0)
            released = self.store.append("pod.released", event_id=new_id("event"), **fields,
                                         metrics=measured | {"lease_seconds": measured["wall_seconds"]})
        return leased, released
