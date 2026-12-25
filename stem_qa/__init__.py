"""Pure-Python QA library and CLI for STEM animation pipelines."""

from .checks import (
    CheckReport,
    DELIVERY_PRESETS,
    Finding,
    QAReport,
    SAFE_ZONE_PRESETS,
    check_audio_samples,
    check_audio_spec,
    check_audio_wav,
    check_glyph_coverage,
    check_glyph_file,
    check_latex_file,
    check_latex_source,
    check_manifest,
    check_numerical,
    check_production_advisories,
    check_safe_zones,
    resolve_delivery_preset,
)

__all__ = [
    "__version__",
    "CheckReport",
    "DELIVERY_PRESETS",
    "Finding",
    "QAReport",
    "SAFE_ZONE_PRESETS",
    "check_audio_samples",
    "check_audio_spec",
    "check_audio_wav",
    "check_glyph_coverage",
    "check_glyph_file",
    "check_latex_file",
    "check_latex_source",
    "check_manifest",
    "check_numerical",
    "check_production_advisories",
    "check_safe_zones",
    "resolve_delivery_preset",
]

__version__ = "1.0.0"
