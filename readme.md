## Video Subtitle Translator
Automatically generates and embeds Turkish subtitles into your videos. Available as a Python script (`python/`) and as a Rust port (`rust/`).


## Features

- Extracts audio from video files
- Transcribes audio to text using Whisper Large V3 Turbo
- Translates the transcription to Turkish using LLaMA 3.3 70B
- Embeds translated subtitles into the original video
- Plain command-line interface

## Requirements

- FFmpeg (with libass, for the `subtitles` filter)
- Groq API key
- Python 3.9+ (benchmarked on 3.13) **or** a Rust toolchain

## Installation

1. Clone the repository:
```bash
git clone https://github.com/johngunerli/video-whisper-rs.git
cd video-whisper-rs
```

2. Install FFmpeg if you don't have it already:
   - On Ubuntu: `sudo apt install ffmpeg`
   - On macOS: `brew install ffmpeg`
   - On Windows: Download from [FFmpeg website](https://ffmpeg.org/download.html)

3. Create a `.env` file in the project root and add your Groq API key:
```
GROQ_API_KEY=your-api-key-here
```

## Usage

### Python

```bash
cd python
uv sync                                        # or: pip install groq python-dotenv
uv run main.py ../input_video.mov -o output_with_subtitles.mp4
```

### Rust

```bash
cd rust
cargo build --release
./target/release/video_whisperr ../input_video.mov -o output_with_subtitles.mp4
```

Both versions run the same pipeline:
   - Extract the audio
   - Transcribe it using Whisper
   - Translate the transcription to Turkish
   - Embed the subtitles into the video

Both honor `GROQ_API_KEY` and an optional `GROQ_BASE_URL`. The Rust version also honors `FFMPEG` to point at a specific ffmpeg binary.

## Python vs Rust

Measured on a 32-core Linux box with `input_video.mov` (8.2 s, 2412x1370 @ 60 fps, 40 MB). Reproduce with `python/.venv/bin/python bench/run.py` (setup steps are in the docstring of `bench/run.py`).

**Method.** These numbers were taken with Groq latency excluded, so they measure the programs and ffmpeg, not the API. The harness now calls the real Groq API, so a fresh run includes network time and will not match this table. The Python run uses 3.13 with `groq` + `python-dotenv`. Times are medians; runs are interleaved, with one discarded warm-up round. Both versions produce byte-identical output (same SRT in, same ffmpeg args).

| Metric | Python | Rust | Change |
|---|---|---|---|
| **Program overhead** (ffmpeg stubbed out; startup + API calls + file handling) | | | |
| Wall time per run | 202 ms | 52 ms | **-74% (3.9x faster)** |
| CPU time per run | 161 ms | 15 ms | **-91% (10.7x less)** |
| Peak memory | 44.2 MB | 22.5 MB | **-49%** |
| **Full pipeline** (real ffmpeg: audio extract + libx264 re-encode) | | | |
| Wall time per run | 2.785 s | 2.678 s | -3.8% (-107 ms) |
| CPU time per run | 48.2 s | 48.4 s | ~0% |
| Peak memory | 2360 MB | 2363 MB | 0% |
| **Footprint** | | | |
| Runtime dependencies | 15 packages, 108 MB | 1 binary, 5.2 MB | **-95% size** |
| Source lines | 104 | 251 | +141% |
| Clean build | n/a | 26 s | |

**What this means.**

- Rust saves a fixed ~100-150 ms (varies run to run) of startup and orchestration per invocation (interpreter start, importing `groq`/`httpx`/`pydantic`) and uses about a tenth of the CPU doing it. That saving does not grow with video length.
- The end-to-end pipeline is dominated by ffmpeg (about 98% of wall time, CPU, and memory) and, in real use, by Groq API latency. In both versions the heavy work is done by ffmpeg, so the end-to-end gain is only ~4-5% on this clip and smaller on longer videos or with real network round-trips. Don't claim a headline speedup beyond what the table shows.
- The clearer wins are deployment: a single 5 MB binary instead of a Python environment, and no interpreter or package install on the target machine. The cost is more code (+147 lines) and a build step.

## Known issue (both versions)

`generate_subtitles` writes the **entire** translated text into every subtitle segment, rather than translating segment by segment. The Rust port keeps this on purpose so the comparison is apples-to-apples. Fixing it (translate per segment) would be a good follow-up and would change the API-call profile.

## File Description

- `python/` - Python implementation (`main.py` CLI, `pyproject.toml`, `uv.lock`)
- `rust/` - Rust port (`src/main.rs` CLI, `src/pipeline.rs` pipeline + unit tests)
- `bench/` - Benchmark harness (`run.py`, `stub_ffmpeg/`). Calls the real Groq API.
- `.env` - Environment file for storing your Groq API key, shared by both versions (not tracked by git; see `.env.example`)
- `input_video.mov` - Example input video file
- `output_with_subtitles.mp4` - Example output video with subtitles


## Demo output:
https://github.com/user-attachments/assets/1c04146c-168e-4d23-b1d2-66df0e91e8b1
