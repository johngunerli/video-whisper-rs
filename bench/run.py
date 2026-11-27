"""Benchmark: Python (main.py) vs Rust port, against the real Groq API.

Scenarios
  full     real ffmpeg, real Groq   -> what a user actually waits for
  orch     stub ffmpeg (instant)    -> startup + orchestration, still including Groq round-trips

Setup (once, from the repo root):
  (cd python && uv sync --group bench)
  (cd rust && cargo build --release)
  mkdir -p bin && ln -sf "$(python/.venv/bin/python -c 'import imageio_ffmpeg;print(imageio_ffmpeg.get_ffmpeg_exe())')" bin/ffmpeg
  (or put any ffmpeg with libass at bin/ffmpeg)

Requires GROQ_API_KEY in the environment or in the repo-root .env. Each run transcribes
and translates the input video, so the defaults spend real API calls.

Usage: python/.venv/bin/python bench/run.py [--full-runs 7] [--orch-runs 30]
"""
import argparse
import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY = ROOT / "python" / ".venv" / "bin" / "python"
RUST_BIN = ROOT / "rust" / "target" / "release" / "video_whisperr"
INPUT = ROOT / "input_video.mov"


def load_root_env():
    """Fill missing variables from the repo-root .env. The runs use a temp cwd, so they cannot find it themselves."""
    path = ROOT / ".env"
    if not path.is_file():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def base_env(ffmpeg_dir):
    env = dict(os.environ)
    env.pop("GROQ_BASE_URL", None)
    env["PATH"] = f"{ffmpeg_dir}{os.pathsep}{env['PATH']}"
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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--full-runs", type=int, default=7)
    ap.add_argument("--orch-runs", type=int, default=30)
    args = ap.parse_args()

    load_root_env()
    if not os.environ.get("GROQ_API_KEY"):
        raise SystemExit("GROQ_API_KEY is not set (environment or repo-root .env)")

    results = {
        "machine": {"cpus": os.cpu_count(), "python": sys.version.split()[0]},
        "input": {"file": INPUT.name, "mb": INPUT.stat().st_size / 1e6},
        "orch": scenario(ROOT / "bench" / "stub_ffmpeg", args.orch_runs),
        "full": scenario(ROOT / "bin", args.full_runs),
        "footprint": footprint(),
    }
    out = ROOT / "bench" / "results"
    out.mkdir(exist_ok=True)
    (out / "results.json").write_text(json.dumps(results, indent=2))
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
