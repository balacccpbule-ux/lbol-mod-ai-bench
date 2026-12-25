#!/usr/bin/env python3
"""Self-contained Colab GPU server launcher for any OpenAI-compatible open-weight LLM.

Features:
- Hardware & disk probe (GPU, VRAM, compute cap, CUDA, PyTorch, /content free GB)
- Primary backend (sm >= 8.9, VRAM >= 78 GB): vLLM FP8 with prefix caching
- Automatic fallback (works on A100-40GB / A100-80GB / L40 / Blackwell):
  official prebuilt ggml-org/llama.cpp CUDA 12.8 (+ optional MTP speculative decoding sidecar)
  with automatic source-build fallback
- Authenticated reverse proxy on 127.0.0.1:8000 -> 127.0.0.1:8001
  * Requires Authorization: Bearer <API_KEY>
  * GET /__control/status, POST /__control/shutdown
- Cloudflare Quick Tunnel exporting /content/endpoint.json (easy Files-panel pickup)
- 20-min idle watchdog + native google.colab.runtime.unassign() to prevent runaway CU burn
"""

from __future__ import annotations

import hmac
import http.client
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

BACKEND_PORT = 8001
PROXY_PORT = 8000
IDLE_TIMEOUT_SEC = int(os.environ.get("IDLE_TIMEOUT_SEC", "1200"))
MODEL_VLLM = os.environ.get("MODEL_VLLM", "Qwen/Qwen4-35B-A3B-FP8")
MODEL_GGUF_REPO = os.environ.get("MODEL_GGUF_REPO", "ggml-org/Qwen4-35B-A3B-GGUF")
GGUF_QUANT_OVERRIDE = os.environ.get("GGUF_QUANT", "").strip()
ENABLE_MTP = os.environ.get("ENABLE_MTP", "1") != "0"
LLAMA_PARALLEL = int(os.environ.get("LLAMA_PARALLEL", "5"))
LLAMA_CTX = int(os.environ.get("LLAMA_CTX", "40960"))

SHUTDOWN_FLAG = Path("/tmp/llm_shutdown.flag")
API_KEY_FILE = Path("/tmp/llm_api_key.txt")
BACKEND_LOG = Path("/tmp/llm_backend.log")
TUNNEL_LOG = Path("/tmp/llm_cloudflared.log")
ATTEMPTS_LOG = Path("/tmp/llm_all_attempts.log")
CLOUDFLARED_BIN = Path("/tmp/cloudflared")
ENDPOINT_FILE = Path("/content/endpoint.json")
ERROR_LOG_FILE = Path("/content/error.log")

PREBUILT_FALLBACK_LLAMA = "https://github.com/ggml-org/llama.cpp/releases/download/b13710/llama-b13710-bin-ubuntu-cuda-12.8-x64.tar.gz"
PREBUILT_FALLBACK_CUDART = "https://github.com/ggml-org/llama.cpp/releases/download/b13710/cudart-llama-b13710-bin-ubuntu-cuda-12.8-x64.tar.gz"

os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
os.environ["TQDM_DISABLE"] = "1"

CU_RATES = {"H100": 18.0, "6000": 8.9, "G4": 8.9, "BLACKWELL": 8.9, "A100": 11.77, "L4": 2.5}


def run(cmd: str, check: bool = False, timeout: int | None = None) -> subprocess.CompletedProcess[str]:
    print(f"$ {cmd}", flush=True)
    return subprocess.run(cmd, shell=True, text=True, check=check, timeout=timeout)


def run_capture(cmd: str, timeout: int = 30) -> str:
    try:
        return subprocess.check_output(cmd, shell=True, text=True, stderr=subprocess.STDOUT, timeout=timeout).strip()
    except Exception as exc:
        return f"ERR: {exc}"


def append_attempt_log(title: str, text: str) -> None:
    try:
        with ATTEMPTS_LOG.open("a", encoding="utf-8") as fh:
            fh.write(f"\n=== {title} ===\n{text.strip()}\n")
    except Exception:
        pass


def est_cu_per_hr(gpu_name: str) -> float:
    u = gpu_name.upper()
    for key, rate in CU_RATES.items():
        if key in u:
            return rate
    return 0.0


def probe_hardware() -> dict[str, Any]:
    csv = run_capture("nvidia-smi --query-gpu=name,memory.total,driver_version,compute_cap --format=csv,noheader")
    parts = [p.strip() for p in (csv.splitlines()[0] if csv and not csv.startswith("ERR:") else "").split(",")]
    gpu_name = parts[0] if len(parts) > 0 else "Unknown"
    m = re.search(r"(\d+)", parts[1]) if len(parts) > 1 else None
    vram_mib = int(m.group(1)) if m else 0
    du = shutil.disk_usage("/content")
    info = {
        "gpu_name": gpu_name,
        "vram_mib": vram_mib,
        "vram_gb": round(vram_mib / 1024.0, 2),
        "driver": parts[2] if len(parts) > 2 else "",
        "compute_cap": parts[3] if len(parts) > 3 else "",
        "free_disk_gb": round(du.free / (1024**3), 2),
    }
    print("HW_PROBE=" + json.dumps(info, ensure_ascii=False), flush=True)
    return info


def download_colab_file(path: Path, wait_sec: float = 3.0) -> None:
    if not path.exists():
        return
    try:
        from google.colab import files as colab_files  # type: ignore

        colab_files.download(str(path))
        if wait_sec > 0:
            time.sleep(wait_sec)
    except Exception as exc:
        print(f"DOWNLOAD_WARN: {exc}", flush=True)


def write_error_dump(reason: str, hw: dict[str, Any] | None = None, exc_text: str = "") -> None:
    sections = [f"REASON: {reason}", f"HW: {json.dumps(hw or {}, ensure_ascii=False)}"]
    if exc_text:
        sections.append("--- EXCEPTION ---\n" + exc_text.strip())
    for label, p, max_l in (("ATTEMPTS", ATTEMPTS_LOG, 120), ("BACKEND", BACKEND_LOG, 120), ("TUNNEL", TUNNEL_LOG, 60)):
        if p.exists():
            lines = p.read_text(encoding="utf-8", errors="replace").splitlines()[-max_l:]
            sections.append(f"--- {label} ---\n" + "\n".join(lines))
    ERROR_LOG_FILE.write_text("\n\n".join(sections) + "\n", encoding="utf-8")
    download_colab_file(ERROR_LOG_FILE, wait_sec=4.0)


def wait_backend_ready(proc: subprocess.Popen[str], timeout_sec: int = 900) -> bool:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return False
        try:
            conn = http.client.HTTPConnection("127.0.0.1", BACKEND_PORT, timeout=3)
            conn.request("GET", "/health")
            resp = conn.getresponse()
            resp.read()
            conn.close()
            if resp.status == 200:
                return True
        except Exception:
            pass
        time.sleep(2.5)
    return False


def try_start_vllm(hw: dict[str, Any]) -> tuple[subprocess.Popen[str] | None, str, str]:
    try:
        cc = float(hw.get("compute_cap") or "0")
    except ValueError:
        cc = 0.0
    if hw["vram_gb"] < 78.0 or hw["free_disk_gb"] < 75.0 or cc < 8.9:
        print(f"SKIP_VLLM vram_gb={hw['vram_gb']} free_disk_gb={hw['free_disk_gb']} cc={cc}", flush=True)
        return None, "", ""
    if run("pip install -q -U uv && uv pip install --system -U vllm huggingface_hub hf_transfer", timeout=600).returncode != 0:
        return None, "", ""
    env = os.environ.copy()
    env["HF_HUB_ENABLE_HF_TRANSFER"] = "1"
    cmd = [
        "vllm", "serve", MODEL_VLLM, "--host", "127.0.0.1", "--port", str(BACKEND_PORT),
        "--dtype", "auto", "--kv-cache-dtype", "fp8", "--gpu-memory-utilization", "0.90",
        "--max-model-len", "16384", "--max-num-seqs", "16", "--enable-prefix-caching", "--trust-remote-code",
    ]
    log_fh = BACKEND_LOG.open("w", encoding="utf-8")
    proc = subprocess.Popen(cmd, stdout=log_fh, stderr=subprocess.STDOUT, text=True, env=env)
    log_fh.close()
    if wait_backend_ready(proc, timeout_sec=900):
        return proc, "vllm", MODEL_VLLM
    proc.terminate()
    return None, "", ""


def find_prebuilt_llama_urls() -> tuple[str, str]:
    try:
        req = urllib.request.Request("https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=10", headers={"User-Agent": "curl/8.0"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            releases = json.loads(resp.read().decode("utf-8", errors="replace"))
        for rel in releases:
            llama_u = cudart_u = ""
            for a in rel.get("assets", []):
                n = a.get("name", "")
                if n.endswith("-bin-ubuntu-cuda-12.8-x64.tar.gz"):
                    if n.startswith("llama-"):
                        llama_u = a.get("browser_download_url", "")
                    elif n.startswith("cudart-llama-"):
                        cudart_u = a.get("browser_download_url", "")
            if llama_u and cudart_u:
                return llama_u, cudart_u
    except Exception as exc:
        append_attempt_log("prebuilt_api_warn", str(exc))
    return PREBUILT_FALLBACK_LLAMA, PREBUILT_FALLBACK_CUDART


def get_or_build_llama_server(hw: dict[str, Any]) -> tuple[Path, dict[str, str]]:
    prebuilt = Path("/content/llama-prebuilt")
    try:
        server_bin = next(prebuilt.rglob("llama-server"), None) if prebuilt.exists() else None
        if server_bin is None:
            llama_u, cudart_u = find_prebuilt_llama_urls()
            shutil.rmtree(prebuilt, ignore_errors=True)
            prebuilt.mkdir(parents=True, exist_ok=True)
            run(f"curl -fsSL '{llama_u}' -o /tmp/llama.tar.gz && curl -fsSL '{cudart_u}' -o /tmp/cudart.tar.gz", check=True, timeout=300)
            run(f"tar -xzf /tmp/llama.tar.gz -C '{prebuilt}' && tar -xzf /tmp/cudart.tar.gz -C '{prebuilt}'", check=True, timeout=180)
            server_bin = next(prebuilt.rglob("llama-server"), None)
        if server_bin is not None:
            os.chmod(server_bin, 0o755)
            env = os.environ.copy()
            dirs = sorted({str(p.parent) for p in prebuilt.rglob("*.so*")} | {"/usr/local/cuda/lib64"})
            if env.get("LD_LIBRARY_PATH"):
                dirs.append(env["LD_LIBRARY_PATH"])
            env["LD_LIBRARY_PATH"] = ":".join(dirs)
            probe = subprocess.run([str(server_bin), "--list-devices"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env, timeout=30)
            if probe.returncode == 0 and "CUDA" in (probe.stdout or "").upper():
                return server_bin, env
    except Exception as exc:
        append_attempt_log("prebuilt_fail", str(exc))
    shutil.rmtree(prebuilt, ignore_errors=True)

    cc = hw.get("compute_cap", "8.0")
    arch = cc.replace(".", "") if re.match(r"^\d+\.\d+$", cc) else "80"
    bdir = Path("/content/llama.cpp")
    sbin = bdir / "build" / "bin" / "llama-server"
    if not sbin.exists():
        run("apt-get update -qq && apt-get install -y -qq cmake ninja-build build-essential libcurl4-openssl-dev git", timeout=300)
        if not bdir.exists():
            run("git clone --depth 1 https://github.com/ggml-org/llama.cpp.git /content/llama.cpp", check=True, timeout=300)
        run(f"cmake -S /content/llama.cpp -B /content/llama.cpp/build -G Ninja -DGGML_CUDA=ON -DCMAKE_CUDA_ARCHITECTURES='{arch}' -DCMAKE_BUILD_TYPE=Release", check=True, timeout=300)
        run("cmake --build /content/llama.cpp/build --target llama-server -j$(nproc)", check=True, timeout=900)
    return sbin, os.environ.copy()


def try_start_llamacpp(hw: dict[str, Any]) -> tuple[subprocess.Popen[str] | None, str, str]:
    quant = GGUF_QUANT_OVERRIDE or ("Q8_0" if hw["free_disk_gb"] >= 65.0 and hw["vram_gb"] >= 70.0 else "Q4_K_M")
    server_bin, llama_env = get_or_build_llama_server(hw)
    run("pip install -q -U huggingface_hub hf_transfer", timeout=180)
    os.environ["HF_HUB_ENABLE_HF_TRANSFER"] = "1"
    from huggingface_hub import snapshot_download  # type: ignore

    patterns = [f"*{quant}*"]
    mtp_file = f"mtp-Qwen4-35B-A3B-{'Q8_0' if quant == 'Q8_0' else 'Q4_0'}.gguf"
    if ENABLE_MTP and "Qwen4-35B-A3B" in MODEL_GGUF_REPO:
        patterns.append(mtp_file)
    dl_dir = snapshot_download(repo_id=MODEL_GGUF_REPO, allow_patterns=patterns, local_dir="/content/model_gguf")
    shards = sorted(Path(dl_dir).glob(f"*{quant}*.gguf"))
    if not shards:
        return None, "", ""
    first_shard = str(shards[0])
    alias = f"{Path(MODEL_GGUF_REPO).name}-{quant}"
    mtp_path = Path(dl_dir) / mtp_file

    variants: list[list[str]] = []
    if ENABLE_MTP and mtp_path.exists():
        variants.append([
            str(server_bin), "--model", first_shard, "--model-draft", str(mtp_path),
            "--spec-type", "draft-mtp", "--spec-draft-n-max", "3",
            "--alias", alias, "--host", "127.0.0.1", "--port", str(BACKEND_PORT),
            "--n-gpu-layers", "99", "--n-gpu-layers-draft", "99",
            "--parallel", str(LLAMA_PARALLEL), "--ctx-size", str(LLAMA_CTX),
            "--flash-attn", "on", "--jinja", "--cache-type-k", "q8_0", "--cache-type-v", "q8_0", "--cache-reuse", "256",
        ])
    variants.extend([
        [
            str(server_bin), "--model", first_shard, "--alias", alias,
            "--host", "127.0.0.1", "--port", str(BACKEND_PORT), "--n-gpu-layers", "99",
            "--parallel", str(LLAMA_PARALLEL), "--ctx-size", str(LLAMA_CTX),
            "--flash-attn", "on", "--jinja", "--cache-type-k", "q8_0", "--cache-type-v", "q8_0", "--cache-reuse", "256",
        ],
        [
            str(server_bin), "-m", first_shard, "--alias", alias,
            "--host", "127.0.0.1", "--port", str(BACKEND_PORT), "-ngl", "99",
            "-np", str(min(4, LLAMA_PARALLEL)), "-c", "24576", "--jinja",
        ],
    ])
    for idx, cmd in enumerate(variants, 1):
        print(f"LAUNCH_LLAMACPP_TRY_{idx}: {' '.join(cmd)}", flush=True)
        log_fh = BACKEND_LOG.open("w", encoding="utf-8")
        proc = subprocess.Popen(cmd, stdout=log_fh, stderr=subprocess.STDOUT, text=True, env=llama_env)
        log_fh.close()
        if wait_backend_ready(proc, timeout_sec=600):
            return proc, "llama.cpp", alias
        append_attempt_log(f"llamacpp_try_{idx}_rc={proc.poll()}", BACKEND_LOG.read_text(encoding="utf-8", errors="replace")[-2000:] if BACKEND_LOG.exists() else "")
        try:
            proc.terminate()
            proc.wait(timeout=10)
        except Exception:
            pass
    return None, "", ""


class ProxyState:
    def __init__(self, api_key: str, backend: str, model: str, gpu_name: str):
        self.api_key, self.backend, self.model, self.gpu_name = api_key, backend, model, gpu_name
        self.start_ts = self.last_active_ts = time.time()
        self.req_count = self.in_flight = 0
        self.lock = threading.Lock()


def start_proxy(state: ProxyState) -> ThreadingHTTPServer:
    hop = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers", "transfer-encoding", "upgrade", "host", "authorization"}

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        def log_message(self, fmt: str, *args: Any) -> None:
            return
        def _send_json(self, code: int, payload: dict[str, Any]) -> None:
            b = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)
        def _forward(self) -> None:
            if not hmac.compare_digest(self.headers.get("Authorization", ""), f"Bearer {state.api_key}"):
                self._send_json(401, {"error": "unauthorized"})
                return
            now = time.time()
            if self.path == "/__control/status":
                with state.lock:
                    p = {"ok": True, "gpu": state.gpu_name, "backend": state.backend, "model": state.model, "uptime_s": round(now - state.start_ts, 1), "idle_s": round(now - state.last_active_ts, 1), "req_count": state.req_count, "in_flight": state.in_flight}
                self._send_json(200, p)
                return
            if self.path == "/__control/shutdown" and self.command == "POST":
                SHUTDOWN_FLAG.write_text(str(now), encoding="utf-8")
                self._send_json(200, {"shutdown": True, "ts": now})
                return
            length = int(self.headers.get("Content-Length", "0") or "0")
            body = self.rfile.read(length) if length > 0 else None
            if self.path.startswith("/v1/"):
                with state.lock:
                    state.last_active_ts = now
                    state.req_count += 1
                    state.in_flight += 1
            fwd = {k: v for k, v in self.headers.items() if k.lower() not in hop}
            if body is not None:
                fwd["Content-Length"] = str(len(body))
            conn = None
            try:
                conn = http.client.HTTPConnection("127.0.0.1", BACKEND_PORT, timeout=240)
                conn.request(self.command, self.path, body=body, headers=fwd)
                resp = conn.getresponse()
                rb = resp.read()
                self.send_response(resp.status, resp.reason)
                for k, v in resp.getheaders():
                    if k.lower() not in hop and k.lower() != "content-length":
                        self.send_header(k, v)
                self.send_header("Content-Length", str(len(rb)))
                self.end_headers()
                self.wfile.write(rb)
            except Exception as exc:
                self._send_json(502, {"error": "backend_proxy_error", "detail": str(exc)})
            finally:
                if conn:
                    conn.close()
                if self.path.startswith("/v1/"):
                    with state.lock:
                        state.in_flight = max(0, state.in_flight - 1)
                        state.last_active_ts = time.time()
        def do_GET(self) -> None: self._forward()
        def do_POST(self) -> None: self._forward()
        def do_OPTIONS(self) -> None: self._forward()

    srv = ThreadingHTTPServer(("127.0.0.1", PROXY_PORT), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def start_cloudflared(timeout_sec: int = 90) -> tuple[subprocess.Popen[str], str]:
    if not CLOUDFLARED_BIN.exists():
        urllib.request.urlretrieve("https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64", str(CLOUDFLARED_BIN))
        os.chmod(CLOUDFLARED_BIN, 0o755)
    lf = TUNNEL_LOG.open("w", encoding="utf-8")
    proc = subprocess.Popen([str(CLOUDFLARED_BIN), "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{PROXY_PORT}"], stdout=lf, stderr=subprocess.STDOUT, text=True)
    lf.close()
    pat = re.compile(r"https://[a-zA-Z0-9-]+\.trycloudflare\.com")
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"cloudflared exited rc={proc.returncode}")
        if TUNNEL_LOG.exists():
            m = pat.search(TUNNEL_LOG.read_text(encoding="utf-8", errors="replace"))
            if m:
                return proc, m.group(0)
        time.sleep(1.0)
    raise TimeoutError("Timed out waiting for trycloudflare URL")


def unassign_runtime() -> None:
    try:
        from google.colab import runtime  # type: ignore

        sys.stdout.flush()
        time.sleep(2.0)
        runtime.unassign()
    except Exception as exc:
        print(f"UNASSIGN_SKIPPED: {exc}", flush=True)


def main() -> int:
    start_ts = time.time()
    SHUTDOWN_FLAG.unlink(missing_ok=True)
    ATTEMPTS_LOG.unlink(missing_ok=True)
    hw = probe_hardware()
    if hw["vram_gb"] < 36.0:
        write_error_dump("insufficient_vram", hw, f"Need >=36GB VRAM, got {hw['vram_gb']}GB")
        return 3

    api_key = secrets.token_hex(16)
    API_KEY_FILE.write_text(api_key, encoding="utf-8")
    backend_proc = tunnel_proc = proxy_srv = state = None
    backend = model = ""
    reason = "unknown"
    exc_text = ""

    try:
        backend_proc, backend, model = try_start_vllm(hw)
        if backend_proc is None:
            backend_proc, backend, model = try_start_llamacpp(hw)
        if backend_proc is None:
            reason = "all_backends_failed"
            return 2
        state = ProxyState(api_key, backend, model, hw["gpu_name"])
        proxy_srv = start_proxy(state)
        tunnel_proc, url = start_cloudflared()
        ep = {"url": url, "api_key": api_key, "model": model, "backend": backend, "gpu": hw["gpu_name"], "vram_gb": hw["vram_gb"], "idle_timeout_sec": IDLE_TIMEOUT_SEC}
        ENDPOINT_FILE.write_text(json.dumps(ep, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print("ENDPOINT_JSON=" + json.dumps(ep, ensure_ascii=False), flush=True)
        download_colab_file(ENDPOINT_FILE, wait_sec=3.0)

        while True:
            time.sleep(5.0)
            if SHUTDOWN_FLAG.exists():
                reason = "control_shutdown"; break
            if backend_proc.poll() is not None:
                reason = f"backend_exited_{backend_proc.returncode}"; break
            if tunnel_proc.poll() is not None:
                reason = f"tunnel_exited_{tunnel_proc.returncode}"; break
            with state.lock:
                idle_s, inflight = time.time() - state.last_active_ts, state.in_flight
            if inflight == 0 and idle_s > IDLE_TIMEOUT_SEC:
                reason = f"idle_timeout_{int(idle_s)}s"; break
        return 0
    except Exception:
        reason = "exception"
        exc_text = traceback.format_exc()
        return 1
    finally:
        elapsed_s = time.time() - start_ts
        rate = est_cu_per_hr(hw["gpu_name"])
        print("COLAB_TELEMETRY=" + json.dumps({"gpu": hw["gpu_name"], "backend": backend, "model": model, "stop_reason": reason, "elapsed_s": round(elapsed_s, 1), "estimated_cu": round(elapsed_s / 3600.0 * rate, 4)}, ensure_ascii=False), flush=True)
        for p in (tunnel_proc, backend_proc):
            if p and p.poll() is None:
                try:
                    p.terminate(); p.wait(timeout=10)
                except Exception:
                    pass
        if proxy_srv:
            proxy_srv.shutdown()
        if reason != "control_shutdown" and not reason.startswith("idle_timeout_"):
            write_error_dump(reason, hw, exc_text)
        if os.environ.get("NO_AUTO_UNASSIGN", "0") != "1":
            unassign_runtime()


if __name__ == "__main__":
    raise SystemExit(main())
