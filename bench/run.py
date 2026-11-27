"""Benchmark: Python (main.py) vs Rust port, against a local mock of the Groq API.

Scenarios
  full     real ffmpeg, mock Groq        -> what a user actually waits for
  orch     stub ffmpeg (instant), mock   -> the cost of the program itself (startup + orchestration)

Setup (once, from the repo root):
  (cd python && uv sync --group bench)
  (cd rust && cargo build --release)
  mkdir -p bin && ln -sf "$(python/.venv/bin/python -c 'import imageio_ffmpeg;print(imageio_ffmpeg.get_ffmpeg_exe())')" bin/ffmpeg
  (or put any ffmpeg with libass at bin/ffmpeg)

Usage: python/.venv/bin/python bench/run.py [--full-runs 7] [--orch-runs 30]
"""
import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY = ROOT / "python" / ".venv" / "bin" / "python"
RUST_BIN = ROOT / "rust" / "target" / "release" / "video_whisperr"
INPUT = ROOT / "input_video.mov"
MOCK_PORT = 8765
MOCK_URL = f"http://127.0.0.1:{MOCK_PORT}"


def base_env(ffmpeg_dir):
    env = dict(os.environ)
    env.update(
        GROQ_API_KEY="mock",
        GROQ_BASE_URL=MOCK_URL,
        PATH=f"{ffmpeg_dir}{os.pathsep}{env['PATH']}",
    )
    return env


def timed(cmd, env, cwd):
    """Run cmd, return (wall_s, cpu_s, peak_rss_mb of process tree)."""
    t0 = time.perf_counter()
    p = subprocess.Popen(cmd, env=env, cwd=cwd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    _, status, ru = os.wait4(p.pid, 0)
    wall = time.perf_counter() - t0
    if os.waitstatus_to_exitcode(status) != 0:
        raise RuntimeError(f"command failed: {cmd}")
    return wall, ru.ru_utime + ru.ru_stime, ru.ru_maxrss / 1024


def impl_cmd(name, workdir):
    if name == "python":
        return [str(PY), str(ROOT / "python" / "main.py"), str(INPUT), "-o", str(Path(workdir) / "out.mp4")]
    return [str(RUST_BIN), str(INPUT), "-o", str(Path(workdir) / "out.mp4")]


def scenario(ffmpeg_dir, runs):
    env = base_env(ffmpeg_dir)
    samples = {"python": [], "rust": []}
    for i in range(runs + 1):  # first round is a warm-up (page cache), discarded
        for name in ("python", "rust"):  # interleave to cancel drift
            with tempfile.TemporaryDirectory() as wd:
                r = timed(impl_cmd(name, wd), env, wd)
            if i > 0:
                samples[name].append(r)
    out = {}
    for name, rs in samples.items():
        walls, cpus, rss = zip(*rs)
        out[name] = {
            "wall_s": statistics.median(walls),
            "wall_min_s": min(walls),
            "wall_max_s": max(walls),
            "cpu_s": statistics.median(cpus),
            "peak_rss_mb": statistics.median(rss),
            "runs": runs,
        }
    return out


def dir_mb(path):
    return sum(f.stat().st_size for f in Path(path).rglob("*") if f.is_file()) / 1e6


def footprint():
    site = next((ROOT / "python" / ".venv" / "lib").glob("python*/site-packages"))
    pkgs = subprocess.run(
        ["uv", "pip", "list", "--python", str(PY), "--format", "json"], capture_output=True, text=True, check=True
    )
    n_py = len(json.loads(pkgs.stdout))
    # Everything except the ffmpeg binary bundled by imageio-ffmpeg (a bench convenience, not an app dep).
    ffmpeg_mb = dir_mb(site / "imageio_ffmpeg")
    lock = (ROOT / "rust" / "Cargo.lock").read_text()
    n_crates = lock.count("[[package]]") - 1  # minus the root crate
    return {
        "python_deps_mb": dir_mb(ROOT / "python" / ".venv") - ffmpeg_mb,
        "python_packages": n_py - 1,  # minus imageio-ffmpeg
        "rust_binary_mb": RUST_BIN.stat().st_size / 1e6,
        "rust_crates_compiled_in": n_crates,
        "python_loc": len((ROOT / "python" / "main.py").read_text().splitlines()),
        "rust_loc": sum(len(p.read_text().splitlines()) for p in (ROOT / "rust" / "src").glob("*.rs")),
    }


def start_mock():
    p = subprocess.Popen([str(PY), str(ROOT / "bench" / "mock_groq.py"), str(MOCK_PORT)])
    for _ in range(100):
        try:
            urllib.request.urlopen(MOCK_URL + "/", timeout=0.2)
        except urllib.error.HTTPError:
            return p  # 404 means it is up
        except Exception:
            time.sleep(0.05)
    p.kill()
    raise RuntimeError("mock server did not start")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--full-runs", type=int, default=7)
    ap.add_argument("--orch-runs", type=int, default=30)
    args = ap.parse_args()

    mock = start_mock()
    try:
        results = {
            "machine": {"cpus": os.cpu_count(), "python": sys.version.split()[0]},
            "input": {"file": INPUT.name, "mb": INPUT.stat().st_size / 1e6},
            "orch": scenario(ROOT / "bench" / "stub_ffmpeg", args.orch_runs),
            "full": scenario(ROOT / "bin", args.full_runs),
            "footprint": footprint(),
        }
    finally:
        mock.terminate()
    out = ROOT / "bench" / "results"
    out.mkdir(exist_ok=True)
    (out / "results.json").write_text(json.dumps(results, indent=2))
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
