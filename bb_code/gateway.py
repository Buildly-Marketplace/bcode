"""Standalone, trusted-LAN Ollama scheduler. Uses only the Python standard library."""
import argparse
from collections import deque
from contextlib import contextmanager
import hashlib
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import os
import select
import socket
import subprocess
import threading
import time

MARKETING = "marketing-qwen2.5:1.5b"
MARKETING_PORTS = {MARKETING: 18471, "marketing-gemma3:4b": 18472}
CODER = "qwen2.5-coder:14b"
PROFILE = "bb-code-agent-" + hashlib.sha256(CODER.encode()).hexdigest()[:12] + ":"
INFERENCE = {"/api/generate", "/api/chat", "/v1/chat/completions", "/v1/completions"}


def coding(model):
    return model in {CODER, PROFILE + "16k", PROFILE + "32k"}


def valid_profile(body):
    source = body.get("from")
    if not isinstance(source, str) or not source:
        return False
    prefix = "bb-code-agent-" + hashlib.sha256(source.encode()).hexdigest()[:12]
    return any(body == {"from": source, "model": f"{prefix}:{size}k", "stream": False,
                        "parameters": {"num_ctx": size * 1024, "temperature": 0.2}}
               for size in (16, 32))


class Scheduler:
    def __init__(self):
        self.cv = threading.Condition()
        self.waiting = []
        self.active = None
        self.recent = deque(maxlen=16)
        self.restore = False
        self.last = time.monotonic()

    def order(self):
        # Age background jobs into the priority class to prevent starvation.
        now = time.monotonic()
        return sorted(self.waiting, key=lambda j: (not j["coding"] and now-j["arrival"] < 45, j["arrival"]))

    @contextmanager
    def reserve(self, model, gone=lambda: False, *, idle=False):
        job = dict(model=model, coding=coding(model), arrival=time.monotonic())
        with self.cv:
            if len(self.waiting) >= 24 or (idle and (self.active or self.waiting)):
                raise TimeoutError("queue busy")
            self.waiting.append(job)
            try:
                while self.active or self.order()[0] is not job:
                    if gone() or time.monotonic()-job["arrival"] > 120:
                        raise TimeoutError("queue timeout")
                    self.cv.wait(.5)
                job["start"] = time.monotonic()
                job["wait"] = round(job["start"]-job["arrival"], 3)
                self.active = job
            finally:
                self.waiting.remove(job)
        try:
            yield job
        finally:
            with self.cv:
                self.last = time.monotonic()
                self.recent.appendleft(dict(model=model, wait=job["wait"],
                    seconds=round(self.last-job["start"], 3), status=job.get("status", 502),
                    **job.get("timings", {})))
                if job.get("status") == 200:
                    self.restore = not job["coding"]
                self.active = None
                self.cv.notify_all()

    def snapshot(self):
        with self.cv:
            now = time.monotonic()
            return dict(version=1, active=self.active["model"] if self.active else None,
                        elapsed=round(now-self.active["start"], 1) if self.active else 0,
                        queue=[dict(model=j["model"], wait=round(now-j["arrival"], 1)) for j in self.order()],
                        recent=list(self.recent))


def timings(chunk):
    if len(chunk) > 1048576:
        return {}
    try:
        data = json.loads(chunk)
    except (ValueError, UnicodeError):
        return {}
    if not isinstance(data, dict) or not data.get("done"):
        return {}
    result = {key: round(data[key + "_duration"]/1e9, 3)
              for key in ("load", "prompt_eval", "eval") if isinstance(data.get(key+"_duration"), int)}
    if data.get("eval_duration") and data.get("eval_count"):
        result["tps"] = round(data["eval_count"]*1e9/data["eval_duration"], 1)
    return result


def monitor(server):
    while True:
        metrics = {}
        try:
            row = subprocess.check_output(["nvidia-smi",
                "--query-gpu=utilization.gpu,memory.used,memory.total", "--format=csv,noheader,nounits"],
                timeout=3, stderr=subprocess.DEVNULL, text=True).splitlines()[0]
            metrics.update(zip(("gpu", "used", "total"), map(int, row.split(","))))
        except (OSError, subprocess.SubprocessError, ValueError, IndexError):
            pass
        conn = http.client.HTTPConnection(*server.upstream, timeout=3)
        try:
            conn.request("GET", "/api/ps")
            metrics["models"] = [m["name"] for m in json.load(conn.getresponse())["models"]]
        except (OSError, ValueError, KeyError, http.client.HTTPException):
            pass
        finally:
            conn.close()
        server.metrics = metrics
        time.sleep(5)


def needs_warmup(q, metrics, now):
    # Never respond to a failed status poll by evicting an unknown workload.
    if "models" not in metrics or q.active or q.waiting or now-q.last < 8:
        return False
    if any(coding(m) for m in metrics["models"]):
        return False
    # Refill an empty GPU after a profile expires or the host restarts.
    # Other clients on the direct port retain their own active model.
    return q.restore or not metrics["models"]


def warmup_blocked(port):
    # Check only when about to load. An empty /api/ps during a model switch
    # does not mean the GPU is idle. Fail closed if ss is unavailable.
    pause = os.getenv("BCODE_WARMUP_PAUSE")
    if pause:
        try:
            if time.time() - os.path.getmtime(pause) < 900:
                return True
        except FileNotFoundError:
            pass
    try:
        return bool(subprocess.check_output(
            ["ss", "-Htn", "state", "established", "sport", "=", f":{port}"],
            timeout=2, stderr=subprocess.DEVNULL).strip())
    except (OSError, subprocess.SubprocessError):
        return True


def warm(server):
    q = server.scheduler
    retry_at = 0
    while True:
        time.sleep(3)
        now = time.monotonic()
        with q.cv:
            if now < retry_at or not needs_warmup(q, server.metrics, now):
                continue
        if warmup_blocked(server.upstream[1]):
            retry_at = now + 30
            continue
        try:
            with q.reserve(CODER, idle=True) as job:
                conn = http.client.HTTPConnection(*server.upstream, timeout=180)
                try:
                    conn.request("POST", "/api/generate", json.dumps(dict(model=CODER, keep_alive=-1,
                        stream=False, options={"num_ctx": 16384})), {"Content-Type": "application/json"})
                    response = conn.getresponse()
                    response.read()
                    job["status"] = response.status
                finally:
                    conn.close()
                    q.restore = False
                    if job.get("status") != 200:
                        retry_at = time.monotonic() + 60
        except (OSError, http.client.HTTPException):
            continue


class Handler(BaseHTTPRequestHandler):
    # Close-delimited responses preserve streaming without buffering the entire reply.
    def log_message(self, *args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def do_GET(self):
        self.forward(False)

    def do_POST(self):
        self.forward(True)

    def forward(self, post):
        if self.headers.get("Origin") or self.headers.get("Transfer-Encoding"):
            return self.send_error(403)
        if not post and self.path == "/bcode/metrics":
            data = json.dumps({**self.server.scheduler.snapshot(), **self.server.metrics,
                               "marketing": self.server.marketing_queue.snapshot()}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
            return
        allowed = INFERENCE | {"/api/show", "/api/create"} if post else {
            "/api/version", "/api/ps", "/api/tags", "/v1/models"}
        if self.path not in allowed:
            return self.send_error(404)
        body = None
        if post:
            try:
                n = int(self.headers.get("Content-Length", "0"))
                if not 0 < n <= 8*1024*1024:
                    return self.send_error(413)
                data = json.loads(self.rfile.read(n))
                model = data.get("model") if isinstance(data, dict) else None
                if not isinstance(model, str) or not model or len(model)>150 or "cloud" in model.lower():
                    return self.send_error(400)
                if self.path == "/api/create" and not valid_profile(data):
                    return self.send_error(403)
                if self.path in ("/api/chat", "/api/generate") and coding(model):
                    if data.get("keep_alive") not in (0, "0"):
                        data["keep_alive"] = -1
                body = json.dumps(data).encode()
            except (ValueError, RecursionError):
                return self.send_error(400)
        if self.path not in INFERENCE:
            return self.proxy(body, {})
        try:
            if model in MARKETING_PORTS:
                with self.server.marketing_queue.reserve(model, self.gone) as job:
                    return self.marketing(data, job)
            with self.server.scheduler.reserve(model, self.gone) as job:
                self.proxy(body, job)
        except TimeoutError:
            self.send_error(503, "Gateway queue busy")

    def marketing(self, data, job):
        # The dedicated llama.cpp server accepts only non-streaming text here.
        opts = data.get("options", {})
        if (self.path != "/api/generate" or data.get("stream") is not False
                or data.get("images") or not isinstance(data.get("prompt"), str)
                or not isinstance(opts, dict) or data.get("format") != "json"):
            job["status"] = 400
            return self.send_error(400, "Expected a JSON text generation request")
        limit = opts.get("num_predict", 1536)
        if type(limit) is not int or not 1 <= limit <= 2048:
            job["status"] = 400
            return self.send_error(400, "Invalid output limit")
        model = data["model"]
        payload = dict(model=model, stream=False, max_tokens=limit,
                       temperature=opts.get("temperature", 0.7),
                       response_format={"type": "json_object"},
                       messages=[dict(role="user", content=data["prompt"])])
        conn = http.client.HTTPConnection("127.0.0.1", MARKETING_PORTS[model], timeout=150)
        try:
            conn.request("POST", "/v1/chat/completions", json.dumps(payload).encode(),
                         {"Content-Type": "application/json"})
            res = conn.getresponse()
            if res.status != 200:
                raise ValueError()
            result = json.loads(res.read(2**20))
            choice = result["choices"][0]
            answer = choice["message"]["content"]
            if choice["finish_reason"] != "stop" or not isinstance(json.loads(answer), dict):
                raise ValueError()
            count = result.get("usage", {}).get("completion_tokens", 0)
            elapsed = time.monotonic() - job["start"]
            body = json.dumps(dict(model=model, response=answer, done=True,
                                   eval_count=count, total_duration=int(elapsed*1e9))).encode()
        except (ValueError, KeyError, IndexError, TypeError, AttributeError, OSError, http.client.HTTPException):
            return self.send_error(502, "Marketing inference unavailable or incomplete")
        finally:
            conn.close()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)
        job["status"] = 200

    def gone(self):
        return bool(select.select([self.connection], [], [], 0)[0]) and not self.connection.recv(1, socket.MSG_PEEK)

    def proxy(self, body, job):
        conn = http.client.HTTPConnection(*self.server.upstream, timeout=420)
        started = False
        try:
            conn.request(self.command, self.path, body, {"Content-Type": "application/json"})
            res = conn.getresponse()
            self.send_response(res.status)
            self.send_header("Content-Type", res.getheader("Content-Type", "application/json"))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            started = True
            first = True
            while line := res.readline(8*1024*1024):
                self.wfile.write(line)
                if first and "start" in job:
                    job["timings"] = {"first": round(time.monotonic()-job["start"], 3)}
                    first = False
                if self.path.startswith("/api/") and b'"done"' in line:
                    job.setdefault("timings", {}).update(timings(line))
            job["status"] = res.status
        except (OSError, http.client.HTTPException):
            if not started:
                self.send_error(502, "Ollama unavailable")
        finally:
            conn.close()


class Gateway(ThreadingHTTPServer):
    def __init__(self, address, upstream, network):
        self.scheduler = Scheduler()
        self.marketing_queue = Scheduler()
        self.metrics = {}
        self.upstream = upstream
        self.networks = tuple(ipaddress.ip_network(item.strip()) for item in network.split(","))
        super().__init__(address, Handler)

    def verify_request(self, request, client_address):
        address = ipaddress.ip_address(client_address[0])
        return any(address in network for network in self.networks)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--bind", default="127.0.0.1")
    parser.add_argument("--allow", default="127.0.0.0/8", help="Comma-separated client CIDRs")
    args = parser.parse_args()
    with Gateway((args.bind, 11435), ("127.0.0.1", 11434), args.allow) as gateway:
        # Startup must respect a model already in use on the direct port.
        for fn in (monitor, warm):
            threading.Thread(target=fn, args=(gateway,), daemon=True).start()
        gateway.serve_forever()
