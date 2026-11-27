mod pipeline;

use std::path::PathBuf;

use anyhow::Result;
use clap::Parser;

/// Generate and embed Turkish subtitles into a video (Rust port of main.py).
#[derive(Parser)]
struct Cli {
    /// Path to the input video
    input: PathBuf,
    /// Path for the output video
    #[arg(short, long, default_value = "output_with_subtitles.mp4")]
    output: PathBuf,
}

#[tokio::main]
async fn main() -> Result<()> {
    let _ = dotenvy::dotenv();
    let cli = Cli::parse();
    let groq = pipeline::Groq::from_env()?;
    pipeline::process_video(&groq, &cli.input, &cli.output).await?;
    println!("{}", cli.output.display());
    Ok(())
}
