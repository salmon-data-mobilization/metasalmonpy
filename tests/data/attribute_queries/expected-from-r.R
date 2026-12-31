#!/usr/bin/env Rscript
# Run from the Python repo root with metasalmon's dev dependencies installed:
#   Rscript --vanilla tests/data/attribute_queries/expected-from-r.R <R checkout> [output.csv]
# Without an output path, print to stdout. Measured through the public
# suggest_semantics() of metasalmon with hub item B-599, which reads WATERBODY
# as a place; without it that one row differs.

args <- commandArgs(trailingOnly = TRUE)
if (!length(args) || length(args) > 2L) stop("Provide an R source checkout and optional output CSV path")
suppressMessages(pkgload::load_all(args[[1L]], quiet = TRUE))

columns <- readr::read_csv(
  "tests/data/attribute_queries/columns.csv",
  col_types = readr::cols(.default = "c")
)
dict <- dplyr::mutate(
  dplyr::select(columns, -"codes"),
  dataset_id = "d1", value_type = "string", term_iri = NA_character_
)
coded <- columns[!is.na(columns$codes), ]
codes <- tibble::tibble(
  dataset_id = "d1", table_id = coded$table_id, column_name = coded$column_name,
  code_value = coded$codes, code_label = NA_character_,
  code_description = NA_character_, term_iri = NA_character_
)
result <- suppressMessages(suggest_semantics(
  NULL, dict, codes = codes, search_fn = function(query, role, sources) tibble::tibble()
))
targets <- attr(result, "semantic_targets", exact = TRUE)
targets <- targets[targets$target_scope == "column", c("table_id", "column_name", "search_role", "search_query")]
readr::write_csv(targets, if (length(args) == 2L) args[[2L]] else stdout())
