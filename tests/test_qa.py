"""Unit tests for stem-animation-qa-cli (stdlib unittest, zero raw CJK)."""

from __future__ import annotations

import io
import json
import math
import struct
import subprocess
import sys
import tempfile
import unittest
import wave
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from stem_qa import (
    check_audio_samples,
    check_audio_wav,
    check_glyph_coverage,
    check_latex_source,
    check_manifest,
    check_numerical,
    check_safe_zones,
)
from stem_qa.cli import main

REPO_ROOT = Path(__file__).resolve().parent.parent


def _write_pcm16_wav(
    path: Path,
    *,
    sample_rate: int = 48000,
    amplitude: float = 0.5,
    freq: float = 440.0,
    duration_sec: float = 0.1,
    channels: int = 1,
) -> None:
    nframes = int(sample_rate * duration_sec)
    frames = bytearray()
    for i in range(nframes):
        val = amplitude * math.sin(2.0 * math.pi * freq * i / sample_rate)
        sample = max(-32768, min(32767, int(round(val * 32767.0))))
        for _ in range(channels):
            frames.extend(struct.pack("<h", sample))
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(frames))


def _write_pcm24_wav(path: Path, *, sample_rate: int = 48000, amplitude: float = 0.5) -> None:
    nframes = 4800
    frames = bytearray()
    for i in range(nframes):
        val = amplitude * math.sin(2.0 * math.pi * 440.0 * i / sample_rate)
        sample = max(-8388608, min(8388607, int(round(val * 8388607.0))))
        u = sample & 0xFFFFFF
        frames.extend((u & 0xFF, (u >> 8) & 0xFF, (u >> 16) & 0xFF))
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(3)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(frames))


class TestLatexChecks(unittest.TestCase):
    def test_clean_mathtext_passes(self) -> None:
        src = "\n".join(
            [
                r"$E = \frac{1}{2} m v^2 + m g h$",
                r"$a \equiv b \ (\mathrm{mod}\ n)$",
                r"$\eta = 95\%$",
                r"$$A \overset{f}{\longrightarrow} B$$",
                r"Price label: \$19",
            ]
        )
        rep = check_latex_source(src, mode="mathtext")
        self.assertTrue(rep.passed, msg=str(rep.findings))
        self.assertEqual(rep.error_count, 0)

    def test_catches_all_mathtext_pitfalls(self) -> None:
        src = "\n".join(
            [
                r"$a \equiv b \pmod{n}$",
                r"$x = 50%$",
                r"$E = mc^2",
                r"$\operatorname{sinc}(x)$",
                r"$A \xrightarrow{f} B$",
            ]
        )
        rep = check_latex_source(src, mode="mathtext")
        self.assertFalse(rep.passed)
        codes = {f.code for f in rep.findings}
        self.assertTrue(
            {
                "LATEX_PMOD",
                "LATEX_UNESCAPED_PERCENT",
                "LATEX_UNMATCHED_DOLLAR",
                "LATEX_UNSUPPORTED_OPERATORNAME",
                "LATEX_UNSUPPORTED_XRIGHTARROW",
            }.issubset(codes)
        )

    def test_mismatched_display_dollar(self) -> None:
        rep = check_latex_source(r"$$E = mc^2$", mode="mathtext")
        self.assertFalse(rep.passed)
        self.assertIn("LATEX_UNMATCHED_DOLLAR", {f.code for f in rep.findings})

    def test_python_ast_mode_ignores_plain_percent_and_catches_tex_arg(self) -> None:
        clean_py = (
            "def plot(ax):\n"
            '    ax.set_title("Wave efficiency: 95% complete")\n'
            '    label = r"$\\eta = 95\\%$"\n'
            "    return label\n"
        )
        self.assertTrue(check_latex_source(clean_py, source_name="scene.py").passed)

        bad_py = (
            "def build():\n"
            '    return Tex(r"Efficiency: 95%")\n'
        )
        rep = check_latex_source(bad_py, source_name="scene.py")
        self.assertFalse(rep.passed)
        self.assertIn("LATEX_UNESCAPED_PERCENT", {f.code for f in rep.findings})

    def test_python_syntax_error_fallback(self) -> None:
        broken_py = 'def broken(:\n    x = r"$\\pmod{3}$"\n'
        rep = check_latex_source(broken_py, source_name="broken.py")
        codes = {f.code for f in rep.findings}
        self.assertIn("LATEX_PARSE_FALLBACK", codes)
        self.assertIn("LATEX_PMOD", codes)


class TestSafeZoneChecks(unittest.TestCase):
    def test_valid_16_9_passes(self) -> None:
        spec = {
            "aspect": "16:9",
            "width": 1920,
            "height": 1080,
            "elements": [
                {"id": "title", "role": "title", "x": 100, "y": 60, "w": 1000, "h": 120, "font_px": 48},
                {"id": "hud", "role": "hud", "x": 1400, "y": 80, "w": 380, "h": 180},
                {"id": "caption", "role": "caption", "x": 200, "y": 820, "w": 1500, "h": 180},
            ],
        }
        rep = check_safe_zones(spec)
        self.assertTrue(rep.passed, msg=str(rep.findings))

    def test_valid_9_16_passes(self) -> None:
        spec = {
            "aspect": "9:16",
            "width": 1080,
            "height": 1920,
            "elements": [
                {"id": "title", "role": "title", "x": 80, "y": 200, "w": 900, "h": 140},
                {"id": "hud", "role": "hud", "x": 80, "y": 380, "w": 840, "h": 180},
                {"id": "caption", "role": "caption", "x": 100, "y": 1360, "w": 780, "h": 220},
            ],
        }
        rep = check_safe_zones(spec)
        self.assertTrue(rep.passed, msg=str(rep.findings))

    def test_catches_aspect_mismatch_clip_overflow_and_small_font(self) -> None:
        spec = {
            "aspect": "16:9",
            "width": 1280,
            "height": 1024,
            "elements": [
                {"id": "bad_box", "role": "caption", "x": -10, "y": 20, "w": 1500, "h": 120, "font_px": 10},
            ],
        }
        rep = check_safe_zones(spec)
        self.assertFalse(rep.passed)
        codes = {f.code for f in rep.findings}
        self.assertIn("SAFE_ZONE_ASPECT_MISMATCH", codes)
        self.assertIn("SAFE_ZONE_FRAME_CLIP", codes)
        self.assertIn("SAFE_ZONE_OVERFLOW", codes)
        self.assertIn("SAFE_ZONE_SMALL_FONT", codes)

    def test_scales_720p_16_9_preset(self) -> None:
        spec = {
            "aspect": "16:9",
            "width": 1280,
            "height": 720,
            "elements": [
                {"id": "title", "role": "title", "x0": 80, "y0": 48, "x1": 1200, "y1": 160},
            ],
        }
        rep = check_safe_zones(spec)
        self.assertTrue(rep.passed)
        self.assertIn("SAFE_ZONE_SCALED_PRESET", {f.code for f in rep.findings})


class TestNumericalChecks(unittest.TestCase):
    def test_energy_conserved_passes(self) -> None:
        rep = check_numerical(
            {
                "energies": [5.0, 5.0005, 4.9994, 5.0001],
                "arrays": {"x": [0.0, 0.5, -0.5, 0.2]},
                "tol": 1e-3,
            }
        )
        self.assertTrue(rep.passed)
        self.assertEqual(rep.metrics["finite_ratio"], 1.0)
        self.assertLessEqual(rep.metrics["energy_max_drift"], 1e-3)

    def test_catches_nan_inf_and_energy_drift(self) -> None:
        rep = check_numerical(
            {
                "energies": [10.0, 10.05, 10.2],
                "arrays": {"psi": [1.0, float("nan"), float("-inf"), "Inf"]},
                "energy_tol": 1e-3,
            }
        )
        self.assertFalse(rep.passed)
        codes = {f.code for f in rep.findings}
        self.assertIn("NUM_NAN_DETECTED", codes)
        self.assertIn("NUM_INF_DETECTED", codes)
        self.assertIn("NUM_ENERGY_DRIFT", codes)
        self.assertEqual(rep.metrics["nan_count"], 1)
        self.assertEqual(rep.metrics["inf_count"], 2)

    def test_zero_initial_energy_and_bounds(self) -> None:
        rep = check_numerical(
            {
                "energies": [0.0, 0.01, -0.02],
                "arrays": {"prob": [-0.1, 0.5, 1.2]},
                "bounds": {"prob": {"min": 0.0, "max": 1.0}},
                "tol": 1e-3,
            }
        )
        self.assertFalse(rep.passed)
        codes = {f.code for f in rep.findings}
        self.assertEqual(rep.metrics["energy_drift_mode"], "absolute")
        self.assertIn("NUM_ENERGY_DRIFT", codes)
        self.assertIn("NUM_OUT_OF_BOUNDS", codes)

    def test_numpy_array_input_if_installed(self) -> None:
        try:
            import numpy as np
        except ImportError:
            self.skipTest("numpy not installed")
        arr = np.linspace(-1.0, 1.0, 16)
        rep = check_numerical({"energies": np.full(16, 2.0), "arrays": {"wave": arr}})
        self.assertTrue(rep.passed)
        self.assertEqual(rep.metrics["total_values"], 32)


class TestAudioChecks(unittest.TestCase):
    def test_clean_48khz_wav_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wav_path = Path(tmp) / "clean.wav"
            _write_pcm16_wav(wav_path, sample_rate=48000, amplitude=0.5)  # ~ -6.02 dBFS
            rep = check_audio_wav(wav_path)
            self.assertTrue(rep.passed, msg=str(rep.findings))
            self.assertEqual(rep.warn_count, 0)
            self.assertEqual(rep.metrics["clip_count"], 0)
            self.assertAlmostEqual(rep.metrics["peak_dbfs"], -6.02, delta=0.1)

    def test_24bit_wav_decodes_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wav_path = Path(tmp) / "clean24.wav"
            _write_pcm24_wav(wav_path, sample_rate=48000, amplitude=0.5)
            rep = check_audio_wav(wav_path)
            self.assertTrue(rep.passed, msg=str(rep.findings))
            self.assertEqual(rep.metrics["sample_width_bytes"], 3)

    def test_catches_wrong_sample_rate_and_clipping(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wav_path = Path(tmp) / "clipped.wav"
            _write_pcm16_wav(wav_path, sample_rate=44100, amplitude=1.2)
            rep = check_audio_wav(wav_path)
            self.assertFalse(rep.passed)
            codes = {f.code for f in rep.findings}
            self.assertIn("AUDIO_SAMPLE_RATE", codes)
            self.assertIn("AUDIO_CLIPPING", codes)
            self.assertIn("AUDIO_PEAK_HIGH", codes)
            self.assertGreater(rep.metrics["clip_count"], 0)

    def test_warns_on_quiet_audio_and_errors_on_silence(self) -> None:
        quiet = check_audio_samples([0.05, -0.05, 0.02, -0.02], 48000)
        self.assertTrue(quiet.passed)
        self.assertIn("AUDIO_PEAK_LOW", {f.code for f in quiet.findings})

        silent = check_audio_samples([0.0, 0.0, 0.0], 48000)
        self.assertFalse(silent.passed)
        self.assertIn("AUDIO_SILENT", {f.code for f in silent.findings})


class TestGlyphChecks(unittest.TestCase):
    def test_ascii_and_math_unicode_modes(self) -> None:
        clean = check_glyph_coverage("E = mc^2, alpha + beta", ascii_only=True)
        self.assertTrue(clean.passed)

        omega = chr(0x03C9)
        arrow = chr(0x2192)
        math_ok = check_glyph_coverage(f"{omega} {arrow} 2*pi", ascii_only=False, allow_math_unicode=True)
        self.assertTrue(math_ok.passed, msg=str(math_ok.findings))

        math_strict = check_glyph_coverage(f"{omega} {arrow} 2*pi", ascii_only=True)
        self.assertFalse(math_strict.passed)
        self.assertIn("GLYPH_NON_ASCII", {f.code for f in math_strict.findings})

    def test_flags_cjk_and_replacement_codepoints(self) -> None:
        sample = "Label: " + chr(0x4E2D) + chr(0x6587) + " " + chr(0xFFFD)
        rep = check_glyph_coverage(sample, ascii_only=True)
        self.assertFalse(rep.passed)
        codes = {f.code for f in rep.findings}
        self.assertIn("GLYPH_CJK_UNSUPPORTED", codes)
        self.assertIn("GLYPH_REPLACEMENT_CHAR", codes)
        self.assertEqual(rep.metrics["cjk_count"], 2)

    def test_fonttools_missing_falls_back_gracefully(self) -> None:
        with mock.patch("stem_qa.checks._load_font_cmap", return_value=None):
            rep = check_glyph_coverage("Hello " + chr(0x4E2D), font_path="fake.ttf")
        self.assertFalse(rep.passed)
        codes = {f.code for f in rep.findings}
        self.assertIn("GLYPH_FONTTOOLS_MISSING", codes)
        self.assertIn("GLYPH_CJK_UNSUPPORTED", codes)
        self.assertEqual(rep.metrics["font_backend"], "stdlib")

    def test_fonttools_cmap_check_when_available(self) -> None:
        try:
            import fontTools  # noqa: F401
        except ImportError:
            self.skipTest("fontTools not installed")
        # Mock only the returned cmap or use a real system font if present.
        candidates = [
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
            Path("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"),
        ]
        font_file = next((p for p in candidates if p.exists()), None)
        if font_file is None:
            self.skipTest("No system TTF found for fontTools integration test")
        ok = check_glyph_coverage("Energy E = mc^2", font_path=font_file)
        self.assertTrue(ok.passed)
        self.assertEqual(ok.metrics["font_backend"], "fonttools")

        bad = check_glyph_coverage("Title " + chr(0x4E2D), font_path=font_file)
        self.assertFalse(bad.passed)
        self.assertIn("GLYPH_MISSING_IN_FONT", {f.code for f in bad.findings})
        self.assertIn("U+4E2D", bad.metrics["missing_codepoints"])


class TestManifestAndCLI(unittest.TestCase):
    def test_clean_manifest_cli_pass_and_json_output(self) -> None:
        manifest = REPO_ROOT / "examples" / "clean_manifest.json"
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            code = main(["check", str(manifest), "--format", "json"])
        self.assertEqual(code, 0)
        payload = json.loads(stdout.getvalue())
        self.assertEqual(payload["status"], "PASS")
        self.assertEqual(len(payload["checks"]), 5)

    def test_buggy_manifest_cli_fail_all_modules(self) -> None:
        manifest = REPO_ROOT / "examples" / "buggy_manifest.json"
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            code = main(["check", str(manifest), "--format", "markdown"])
        self.assertEqual(code, 1)
        out = stdout.getvalue()
        self.assertIn("**FAIL**", out)
        report = check_manifest(manifest)
        self.assertEqual(len(report.checks), 5)
        for chk in report.checks:
            self.assertFalse(chk.passed, msg=f"Expected module {chk.module} to fail")

    def test_cli_missing_file_returns_exit_2(self) -> None:
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            code = main(["check", str(REPO_ROOT / "does_not_exist.json")])
        self.assertEqual(code, 2)

    def test_cli_fail_on_warn_flag(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            audio_json = Path(tmp) / "quiet.json"
            audio_json.write_text(
                json.dumps(
                    {
                        "sample_rate": 48000,
                        "channels": 1,
                        "num_samples": 48000,
                        "peak_dbfs": -20.0,
                        "rms_dbfs": -30.0,
                        "clip_count": 0,
                    }
                ),
                encoding="utf-8",
            )
            with redirect_stdout(io.StringIO()):
                self.assertEqual(main(["audio", str(audio_json)]), 0)
            with redirect_stdout(io.StringIO()):
                self.assertEqual(main(["audio", str(audio_json), "--fail-on-warn"]), 1)

    def test_module_invocation_smoke(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-m", "stem_qa", "check", "examples/clean_manifest.json"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr + proc.stdout)
        self.assertIn("Overall: PASS", proc.stdout)

    def test_cli_markdown_flag_clean_and_buggy(self) -> None:
        clean_manifest = REPO_ROOT / "examples" / "clean_manifest.json"
        buf_ok = io.StringIO()
        with redirect_stdout(buf_ok):
            code_ok = main(["check", str(clean_manifest), "--markdown"])
        self.assertEqual(code_ok, 0)
        md_ok = buf_ok.getvalue()
        self.assertIn("img.shields.io/badge/STEM_QA-PASS-brightgreen", md_ok)
        self.assertIn("Video / Media QA Check", md_ok)
        self.assertIn("| **Resolution** | `1920x1080` (`16:9`) |", md_ok)
        self.assertIn("| **FPS** | `60 fps` |", md_ok)
        self.assertIn("| **Codec** | `h264` |", md_ok)
        self.assertIn("| **Duration** | `10.00 s` |", md_ok)
        self.assertIn("| **Peak dBFS** | `-6.20 dBFS` |", md_ok)
        self.assertIn("| **Clipping** | `0 sample(s)` |", md_ok)

        buggy_manifest = REPO_ROOT / "examples" / "buggy_manifest.json"
        buf_fail = io.StringIO()
        with redirect_stdout(buf_fail):
            code_fail = main(["check", str(buggy_manifest), "--markdown"])
        self.assertEqual(code_fail, 1)
        md_fail = buf_fail.getvalue()
        self.assertIn("img.shields.io/badge/STEM_QA-FAIL-critical", md_fail)
        self.assertIn("| **Resolution** | `1080x1920` (`9:16`) |", md_fail)
        self.assertIn("| **FPS** | `24 fps` |", md_fail)
        self.assertIn("| **Codec** | `mpeg4` |", md_fail)
        self.assertIn("| **Duration** | `5.00 s` |", md_fail)
        self.assertIn("| **Peak dBFS** | `0.00 dBFS` | `-6.0 +/- 3.0 dBFS` | **FAIL** |", md_fail)
        self.assertIn("| **Clipping** | `42 sample(s)` | `0 sample(s)` | **FAIL** |", md_fail)

    def test_cli_audio_markdown_flag(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wav_path = Path(tmp) / "narration.wav"
            _write_pcm16_wav(wav_path, sample_rate=48000, amplitude=0.5, duration_sec=0.2)
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = main(["audio", str(wav_path), "--markdown"])
            self.assertEqual(code, 0)
            md = buf.getvalue()
            self.assertIn("img.shields.io/badge/STEM_QA-PASS-brightgreen", md)
            self.assertIn("| **Duration** | `0.20 s` |", md)
            self.assertIn("| **Clipping** | `0 sample(s)` | `0 sample(s)` | **PASS** |", md)
            self.assertIn("| **Resolution** | `N/A` |", md)


if __name__ == "__main__":
    unittest.main()
