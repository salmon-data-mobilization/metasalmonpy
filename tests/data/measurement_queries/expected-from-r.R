#!/usr/bin/env Rscript
# Run from the Python repo root with metasalmon's dev dependencies installed:
#   Rscript --vanilla tests/data/measurement_queries/expected-from-r.R <R checkout> [output.csv]
# Without an output path, print to stdout. The fixture was measured at R main
# 8459be7200c3d4f5073cdba4b377f84154af9649, via the public suggest_semantics().
# The headers start with the B-441 discovery probe's 20 names. Force the role
# as that probe did, to test measurement queries independently of inference.

measure_queries <- function(metasalmon_src, output = stdout()) {
  # R breaks ties in paired-unit frequencies using the order of table levels.
  old_collation <- Sys.getlocale("LC_COLLATE")
  on.exit(Sys.setlocale("LC_COLLATE", old_collation), add = TRUE)
  stopifnot(Sys.setlocale("LC_COLLATE", "C") == "C")
  suppressMessages(pkgload::load_all(metasalmon_src, quiet = TRUE))
  cases <- jsonlite::fromJSON(
    "tests/data/measurement_queries/cases.json", simplifyVector = FALSE
  )
  lookup <- function(query, role, sources) tibble::tibble()
  rows <- list()
  for (case in names(cases)) {
    spec <- cases[[case]]
    resources <- dictionaries <- list()
    for (table_id in names(spec)) {
      measurements <- spec[[table_id]]$measurements
      units <- spec[[table_id]]$units
      columns <- lapply(measurements, function(x) c(1.5, 2.5, 3.5, 4.5, 5.5))
      unit_columns <- lapply(units, function(values) {
        vapply(values, function(x) if (is.null(x)) NA_character_ else x, character(1))
      })
      resources[[table_id]] <- tibble::as_tibble(c(columns, unit_columns))
      dict <- infer_dictionary(resources[[table_id]], dataset_id = "d1", table_id = table_id)
      dict$column_role <- ifelse(dict$column_name %in% names(measurements), "measurement", "attribute")
      for (i in seq_along(measurements)) {
        for (field in names(measurements[[i]])) {
          dict[[field]][dict$column_name == names(measurements)[[i]]] <- measurements[[i]][[field]]
        }
      }
      dictionaries[[table_id]] <- dict
    }

    data <- if (length(resources) == 1L) resources[[1L]] else resources
    result <- suppressMessages(suggest_semantics(data, dplyr::bind_rows(dictionaries), search_fn = lookup))
    targets <- attr(result, "semantic_targets", exact = TRUE)
    for (table_id in names(spec)) {
      for (column in names(spec[[table_id]]$measurements)) {
        role_query <- function(field) {
          hits <- targets$search_query[targets$table_id == table_id &
            targets$column_name == column & targets$target_sdp_field == field]
          stopifnot(length(hits) <= 1L)
          if (length(hits)) hits[[1L]] else ""
        }
        rows[[length(rows) + 1L]] <- tibble::tibble(
          case = case, table_id = table_id, column_name = column,
          variable = role_query("term_iri"), unit = role_query("unit_iri"),
          statistical_modifier = role_query("statistical_modifier_iri")
        )
      }
    }
  }
  readr::write_csv(dplyr::bind_rows(rows), output)
}

args <- commandArgs(trailingOnly = TRUE)
if (!length(args) || length(args) > 2L) stop("Provide an R source checkout and optional output CSV path")
measure_queries(metasalmon_src = args[[1L]], output = if (length(args) == 2L) args[[2L]] else stdout())