"""End to end on a real fixture: render, `minutes transcribe`'s pipeline, the
summary, and the scores, with the real tools. Opt in with `pytest -m e2e`; each
test is skipped when a tool or model it needs is missing (any machine but a Mac
set up with setup.sh)."""

import shutil
from pathlib import Path

import pytest

from minutes.adapters.claude_cli import ClaudeCLI, find_executable
from minutes.adapters.macos_say import MacOSSay
from minutes.adapters.whisper_cpp import MODELS, VAD_MODEL, WhisperCpp, default_model
from minutes.evals.end_to_end import run_case
from minutes.evals.judge import LLMJudge
from minutes.evals.ported_pipeline import PortedPipeline
from minutes.evals.transcription import compare
from minutes.evals.transcription_cli import BASELINE, load_report, machine_environment
from minutes.fixtures.cli import DEFAULT_DIR, run_render
from minutes.fixtures.render import Variant
from minutes.summary.cli import DEFAULT_PROMPT
from minutes.summary.summarizer import LLMSummarizer

pytestmark = pytest.mark.e2e

CASE = "daily-en"  # the shortest fixture: about two minutes of audio
VARIANT = Variant.HEADSET


def installed(tool: str) -> bool:
    return Path(find_executable(tool)).is_absolute()


needs_transcription = pytest.mark.skipif(
    not (
        shutil.which("say")
        and all(
            installed(t) for t in ("whisper-cli", "whisper-vad-speech-segments", "ffmpeg", "speech")
        )
        and (MODELS / VAD_MODEL).exists()
        and default_model().exists()
        # The baseline was made with the default model; another one moves the WER.
        and default_model().name == "ggml-large-v3-turbo-q5_0.bin"
    ),
    # `speech` also needs the network to start: offline, speaker accuracy drops.
    reason="needs macOS say, whisper.cpp, ffmpeg, speech and the Whisper models (setup.sh)",
)
needs_claude = pytest.mark.skipif(not installed("claude"), reason="needs the claude CLI")


@pytest.fixture(scope="module")
def rendering(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("rendered")
    run_render(MacOSSay(), [CASE], DEFAULT_DIR, out, [VARIANT])
    return out / VARIANT / CASE


@needs_transcription
def test_the_transcript_matches_the_baseline(rendering: Path, tmp_path: Path) -> None:
    result = run_case(f"{VARIANT}/{CASE}", rendering, tmp_path, PortedPipeline(WhisperCpp()), None)
    reference = load_report(BASELINE)
    assert reference is not None
    current = result.as_report("e2e", machine_environment()).results
    # Quality only: time depends on what else the machine is doing during the tests.
    worse = [
        c
        for c in compare(current, reference.results)
        if c.verdict == "worse" and c.metric not in ("seconds", "realtime_factor")
    ]
    assert worse == []
    assert list(tmp_path.glob("audio/*.wav"))  # the run keeps its audio


@needs_transcription
@needs_claude
def test_the_summary_finds_the_action_items(rendering: Path, tmp_path: Path) -> None:
    summarizer = LLMSummarizer(ClaudeCLI(), DEFAULT_PROMPT.read_text(encoding="utf-8"))
    result = run_case(
        f"{VARIANT}/{CASE}",
        rendering,
        tmp_path,
        PortedPipeline(WhisperCpp()),
        (summarizer, LLMJudge(ClaudeCLI())),
    )
    assert result.summary is not None
    assert (tmp_path / "summary.md").exists()
    # A loose floor, not the baseline: one LLM run varies.
    score = result.summary.action_items.score
    assert score.recall is not None and score.recall >= 0.5
