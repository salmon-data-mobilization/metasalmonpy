"""
metasalmonpy: Python helpers for Salmon Data Packages (SDPs).

This mirrors the metasalmon R package at a feature level so Python users can
infer dictionaries, validate metadata, search ontology terms, and build/read
Frictionless-style Salmon Data Packages.
"""

__version__ = "0.6.4"

from .catalogue_discovery import capture_catalogue_query
from .dictionary import (
    apply_salmon_dictionary,
    infer_column_role,
    infer_dictionary,
    infer_value_type,
    validate_dictionary,
)
from .github_io import github_raw_url, ms_setup_github, read_github_csv, read_github_csv_dir
from .ices_vocab import ices_code_types, ices_codes, ices_find_code_types, ices_find_codes
from .package_io import (
    create_sdp,
    create_salmon_datapackage,
    create_salmon_datapackage_from_data,
    infer_salmon_datapackage_artifacts,
    read_salmon_datapackage,
    validate_salmon_datapackage,
    write_salmon_datapackage,
)
from .dwc_dp import suggest_dwc_mappings
from .dwc_dp_export import dwc_dp_build_descriptor
from .edh_xml import (
    edh_build_hnap_xml,
    edh_build_iso19139_xml,
    write_edh_xml_from_sdp,
)
from .eml import write_eml_from_sdp
from .knb_publication import publish_sdp_to_knb
from .measurement_decompositions import (
    read_sdp_measurement_decompositions,
    validate_sdp_measurement_decompositions,
    write_sdp_measurement_decompositions,
)
from .observation_structures import (
    extract_sdp_observations,
    read_sdp_observation_structures,
    validate_sdp_observation_structures,
    write_sdp_observation_structures,
)
from .reproducibility import (
    read_sdp_reproducibility_manifest,
    validate_sdp_reproducibility_manifest,
    write_sdp_reproducibility_manifest,
)
from .sdp_methods import (
    migrate_sdp_methods,
    read_sdp_methods,
    validate_sdp_methods,
    write_sdp_methods,
)
from .semantic_closure import write_sdp_semantic_closure
from .semantic_iri_verification import verify_sdp_semantic_iris
from .metadata import InvalidUTF8Error
from .metadata_write import apply_sdp_semantics
from .review_console import (
    SemanticReview,
    accept_suggestion,
    reject_suggestion,
    review_semantics,
    semantic_llm_assessments,
    semantic_suggestions,
)
from .sdp_field_setters import (
    MetadataReview,
    review_metadata,
    set_sdp_code,
    set_sdp_column,
    set_sdp_dataset,
    set_sdp_table,
)
from .semantics import apply_semantic_suggestions, suggest_semantics
from .sssom import (
    SssomMappingSet,
    read_sssom_mapping_set,
    validate_sdp_sssom,
    write_sdp_sssom,
)
from .term_search import benchmark_term_ranking_fixtures, find_terms, sources_for_role
from .term_deduplication import deduplicate_proposed_terms, suggest_facet_schemes
from .validation import validate_semantics
from .ontology_fetch import fetch_salmon_ontology
from .ontology_release import OntologyReleaseError
from .nuseds import (
    nuseds_enumeration_method_crosswalk,
    nuseds_estimate_classification_crosswalk,
    nuseds_estimate_method_crosswalk,
)
from .term_requests import detect_semantic_term_gaps, render_ontology_term_request, submit_term_request_issues
from .version_check import check_for_updates
from .chat_decomposition import chat_decomposition
from .semantic_review_deprecation import LLMDeprecationWarning
from .semantic_review_ingest import SemanticReviewError, ingest_semantic_assessments
from .semantic_review_packet import write_semantic_review_packet

__all__ = [
    "__version__",
    "InvalidUTF8Error",
    "LLMDeprecationWarning",
    "MetadataReview",
    "OntologyReleaseError",
    "SemanticReview",
    "SemanticReviewError",
    "SssomMappingSet",
    "accept_suggestion",
    "apply_salmon_dictionary",
    "apply_sdp_semantics",
    "apply_semantic_suggestions",
    "benchmark_term_ranking_fixtures",
    "chat_decomposition",
    "capture_catalogue_query",
    "check_for_updates",
    "create_salmon_datapackage",
    "create_salmon_datapackage_from_data",
    "create_sdp",
    "deduplicate_proposed_terms",
    "detect_semantic_term_gaps",
    "dwc_dp_build_descriptor",
    "edh_build_hnap_xml",
    "edh_build_iso19139_xml",
    "extract_sdp_observations",
    "fetch_salmon_ontology",
    "find_terms",
    "github_raw_url",
    "ices_code_types",
    "ices_codes",
    "ices_find_code_types",
    "ices_find_codes",
    "infer_column_role",
    "infer_dictionary",
    "infer_salmon_datapackage_artifacts",
    "infer_value_type",
    "ingest_semantic_assessments",
    "migrate_sdp_methods",
    "ms_setup_github",
    "nuseds_enumeration_method_crosswalk",
    "nuseds_estimate_classification_crosswalk",
    "nuseds_estimate_method_crosswalk",
    "publish_sdp_to_knb",
    "read_github_csv",
    "read_github_csv_dir",
    "read_salmon_datapackage",
    "read_sdp_measurement_decompositions",
    "read_sdp_methods",
    "read_sdp_observation_structures",
    "read_sdp_reproducibility_manifest",
    "read_sssom_mapping_set",
    "reject_suggestion",
    "render_ontology_term_request",
    "review_metadata",
    "review_semantics",
    "semantic_llm_assessments",
    "semantic_suggestions",
    "set_sdp_code",
    "set_sdp_column",
    "set_sdp_dataset",
    "set_sdp_table",
    "sources_for_role",
    "submit_term_request_issues",
    "suggest_dwc_mappings",
    "suggest_facet_schemes",
    "suggest_semantics",
    "validate_dictionary",
    "validate_salmon_datapackage",
    "validate_sdp_measurement_decompositions",
    "validate_sdp_methods",
    "validate_sdp_observation_structures",
    "validate_sdp_reproducibility_manifest",
    "validate_sdp_sssom",
    "verify_sdp_semantic_iris",
    "validate_semantics",
    "write_edh_xml_from_sdp",
    "write_eml_from_sdp",
    "write_salmon_datapackage",
    "write_sdp_measurement_decompositions",
    "write_sdp_methods",
    "write_sdp_observation_structures",
    "write_sdp_reproducibility_manifest",
    "write_sdp_semantic_closure",
    "write_sdp_sssom",
    "write_semantic_review_packet",
]


def _startup_message() -> None:
    """Say on import that releases are frequent, as ``library(metasalmon)`` does.

    Two lines on stderr, never stdout, and no network request:
    ``check_for_updates()`` runs only when the user calls it. Set
    ``METASALMONPY_QUIET=1`` to hide it, as ``suppressPackageStartupMessages()``
    does in R. A worker process of ``multiprocessing`` shows nothing, so a pool
    gives one copy. Not a warning, so ``python -W error`` still imports the package,
    and no fault of the stream (``None`` under pythonw, or closed) stops the
    import.
    """
    import os
    import sys

    try:
        if os.environ.get("METASALMONPY_QUIET", "").strip().lower() not in ("", "0", "false"):
            return
        # A worker of multiprocessing imports the package again under spawn and
        # forkserver, and so does the fork server itself. Only the process that
        # the user started shows the message. ``_inheriting`` is the flag that
        # multiprocessing sets while such a process runs the main script again;
        # the fork server has the name and the parent of a main process.
        process = sys.modules.get("multiprocessing.process")
        if process is not None:
            current = process.current_process()
            if (
                current.name != "MainProcess"
                or process.parent_process() is not None
                or getattr(current, "_inheriting", False)
            ):
                return
        sys.stderr.write(
            f"metasalmonpy {__version__}\n"
            "This package changes often. Run metasalmonpy.check_for_updates() "
            "to see if there is a newer release.\n"
        )
    except Exception:
        pass


_startup_message()
del _startup_message
