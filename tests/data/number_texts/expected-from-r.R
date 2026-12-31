#!/usr/bin/env Rscript
# Run from the Python repo root with metasalmon's dev dependencies installed:
#   Rscript --vanilla tests/data/number_texts/expected-from-r.R <R checkout>
# It keeps the texts of expected.csv and writes the verdict of metasalmon on
# each one, as the value of a `number` column. metasalmon needs hub item B-583.

args <- commandArgs(trailingOnly = TRUE)
if (length(args) != 1L) stop("Provide an R source checkout")
suppressMessages(pkgload::load_all(args[[1L]], quiet = TRUE, helpers = FALSE))

path <- "tests/data/number_texts/expected.csv"
rows <- readr::read_csv(
  path,
  col_types = readr::cols(.default = "c"),
  na = character(),
  trim_ws = FALSE
)
rows$reason <- vapply(rows$text, function(text) {
  .ms_convert_declared_tokens(text, "number")$reason %||% ""
}, character(1), USE.NAMES = FALSE)
readr::write_csv(rows, path)
