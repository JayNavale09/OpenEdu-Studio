"""OpenEdu-Studio v2.0 core package."""

from core.config import load_config
from core.corpus_engine import CorpusEngine, IngestStats
from core.exam_simulator import (
    SimulatorValidationError,
    compile_exam_simulator,
    scaffold_traps_from_bundle,
    validate_simulator_deck,
)
from core.link_stamper import stamp_pdf
from core.vault_engine import (
    compile_vault_html,
    compile_vault_pdf,
    render_vault_html,
    weasyprint_available,
)

__version__ = "2.0.0"

__all__ = [
    "__version__",
    "load_config",
    "CorpusEngine",
    "IngestStats",
    "SimulatorValidationError",
    "compile_exam_simulator",
    "scaffold_traps_from_bundle",
    "validate_simulator_deck",
    "stamp_pdf",
    "compile_vault_html",
    "compile_vault_pdf",
    "render_vault_html",
    "weasyprint_available",
]
