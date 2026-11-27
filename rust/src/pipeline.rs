use std::env;
use std::path::{Path, PathBuf};
use std::process::Stdio;

use anyhow::{Context, Result, bail};
use reqwest::multipart::{Form, Part};
use serde::Deserialize;
use serde_json::json;
use tokio::process::Command;

const WHISPER_MODEL: &str = "whisper-large-v3-turbo";
const TRANSLATE_MODEL: &str = "llama-3.3-70b-versatile";
const DEFAULT_BASE_URL: &str = "https://api.groq.com";

#[derive(Debug, Deserialize)]
struct Transcription {
    text: String,
    segments: Vec<Segment>,
}

#[derive(Debug, Deserialize)]
struct Segment {
    start: f64,
    end: f64,
}

#[derive(Debug, Deserialize)]
struct ChatCompletion {
    choices: Vec<Choice>,
}

#[derive(Debug, Deserialize)]
struct Choice {
    message: Message,
}

#[derive(Debug, Deserialize)]
struct Message {
    content: String,
}

pub struct Groq {
    http: reqwest::Client,
    api_key: String,
    base_url: String,
}

impl Groq {
    /// Reads `GROQ_API_KEY` and (optionally) `GROQ_BASE_URL`, same as the Python SDK.
    pub fn from_env() -> Result<Self> {
        let api_key = env::var("GROQ_API_KEY").context("GROQ_API_KEY is not set")?;
        let base_url = env::var("GROQ_BASE_URL").unwrap_or_else(|_| DEFAULT_BASE_URL.into());
        Ok(Self {
            http: reqwest::Client::new(),
            api_key,
            base_url: base_url.trim_end_matches('/').to_owned(),
        })
    }

    async fn transcribe(&self, audio_path: &Path) -> Result<Transcription> {
        let bytes = tokio::fs::read(audio_path).await?;
        let file_name = audio_path
            .file_name()
            .map(|n| n.to_string_lossy().into_owned())
            .unwrap_or_else(|| "audio.m4a".into());
        let form = Form::new()
            .part("file", Part::bytes(bytes).file_name(file_name))
            .text("model", WHISPER_MODEL)
            .text("response_format", "verbose_json");

        let resp = self
            .http
            .post(format!("{}/openai/v1/audio/transcriptions", self.base_url))
            .bearer_auth(&self.api_key)
            .multipart(form)
            .send()
            .await?
            .error_for_status()?;
        Ok(resp.json().await?)
    }

    async fn translate_to_turkish(&self, text: &str) -> Result<String> {
        let resp = self
            .http
            .post(format!("{}/openai/v1/chat/completions", self.base_url))
            .bearer_auth(&self.api_key)
            .json(&json!({
                "model": TRANSLATE_MODEL,
                "messages": [
                    {"role": "system", "content": "Translate the following text to Turkish:"},
                    {"role": "user", "content": text},
                ],
                "temperature": 1,
                "top_p": 1,
                "stream": false,
            }))
            .send()
            .await?
            .error_for_status()?;
        let completion: ChatCompletion = resp.json().await?;
        completion
            .choices
            .into_iter()
            .next()
            .map(|c| c.message.content)
            .context("translation response had no choices")
    }
}

fn ffmpeg_bin() -> String {
    env::var("FFMPEG").unwrap_or_else(|_| "ffmpeg".into())
}

async fn run_ffmpeg(args: &[&str]) -> Result<()> {
    let status = Command::new(ffmpeg_bin())
        .args(args)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .status()
        .await
        .context("failed to launch ffmpeg")?;
    if !status.success() {
        bail!("ffmpeg exited with {status}");
    }
    Ok(())
}

pub fn format_timestamp(seconds: f64) -> String {
    let total_ms = (seconds * 1000.0).round() as u64;
    let (h, m, s, ms) = (
        (total_ms / 3_600_000) % 24,
        (total_ms / 60_000) % 60,
        (total_ms / 1000) % 60,
        total_ms % 1000,
    );
    format!("{h:02}:{m:02}:{s:02},{ms:03}")
}

fn build_srt(segments: &[Segment], translated: &str) -> String {
    // Parity with main.py: the whole translated text is written for every segment.
    let mut out = String::new();
    for (i, seg) in segments.iter().enumerate() {
        out.push_str(&format!(
            "{}\n{} --> {}\n{}\n\n",
            i + 1,
            format_timestamp(seg.start),
            format_timestamp(seg.end),
            translated
        ));
    }
    out
}

fn escape_filter_path(path: &Path) -> String {
    path.to_string_lossy()
        .replace('\\', "\\\\")
        .replace(':', "\\:")
        .replace('\'', "\\'")
}

fn scratch_dir() -> Result<PathBuf> {
    let nanos = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)?
        .as_nanos();
    let dir = env::temp_dir().join(format!("video_whisperr-{}-{nanos}", std::process::id()));
    std::fs::create_dir_all(&dir)?;
    Ok(dir)
}

/// Full pipeline: extract audio -> transcribe -> translate -> burn subtitles into `output`.
pub async fn process_video(groq: &Groq, input: &Path, output: &Path) -> Result<()> {
    let dir = scratch_dir()?;
    let result = process_in(groq, input, output, &dir).await;
    let _ = tokio::fs::remove_dir_all(&dir).await;
    result
}

async fn process_in(groq: &Groq, input: &Path, output: &Path, dir: &Path) -> Result<()> {
    let audio = dir.join("extracted_audio.m4a");
    let srt = dir.join("subtitles.srt");
    let input_s = input.to_string_lossy();
    let output_s = output.to_string_lossy();

    run_ffmpeg(&[
        "-i",
        &input_s,
        "-q:a",
        "0",
        "-map",
        "a",
        &audio.to_string_lossy(),
        "-y",
    ])
    .await?;

    let transcription = groq.transcribe(&audio).await?;
    let translated = groq.translate_to_turkish(&transcription.text).await?;
    tokio::fs::write(&srt, build_srt(&transcription.segments, &translated)).await?;

    let filter = format!(
        "subtitles={}:force_style='FontSize=12,PrimaryColour=&HFFFFFF&'",
        escape_filter_path(&srt)
    );
    run_ffmpeg(&[
        "-i", &input_s, "-vf", &filter, "-c", "libx264", "-c:a", "aac", "-strict", "-2", &output_s,
        "-y",
    ])
    .await
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn timestamps_match_python_format() {
        assert_eq!(format_timestamp(0.0), "00:00:00,000");
        assert_eq!(format_timestamp(3661.5), "01:01:01,500");
        assert_eq!(format_timestamp(8.22), "00:00:08,220");
    }

    #[test]
    fn srt_repeats_translation_per_segment() {
        let segs = vec![
            Segment {
                start: 0.0,
                end: 1.0,
            },
            Segment {
                start: 1.0,
                end: 2.5,
            },
        ];
        let srt = build_srt(&segs, "merhaba");
        assert_eq!(
            srt,
            "1\n00:00:00,000 --> 00:00:01,000\nmerhaba\n\n2\n00:00:01,000 --> 00:00:02,500\nmerhaba\n\n"
        );
    }
}
