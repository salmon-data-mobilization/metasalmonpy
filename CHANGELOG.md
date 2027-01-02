# Changelog

## Unreleased

* **`import metasalmonpy` now shows a short reminder**, as `library(metasalmon)` does: the installed version, and a line that says to run `metasalmonpy.check_for_updates()` to see if there is a newer release. It goes to stderr, never to stdout, and the import makes no network request. Set the environment variable `METASALMONPY_QUIET=1` to hide it.

* **`read_salmon_datapackage()` stops for a damaged CSV file and names it, and reads a packed file as a plain one** (hub item B-664, the metasalmonpy half of metasalmon's B-663). The read stops, and the message names the file, for a NUL byte, which a file in UTF-16 has, for a quote that does not close, for a packed file that is cut short and for a metadata CSV with no header line. A row with fewer cells than the header gets one warning with the file and the rows.
  - A `.csv.gz`, `.csv.bz2`, `.csv.xz` or `.zip` file is unpacked first, so a carriage return in a cell no longer splits its row, and a comma at the end of each row no longer stops the read. A tab before a quote opens a value in quotes, as a space does. A quote that is not written twice stops the read where a comma or a line break is before it in its value: such a quote joined two rows or two cells with no message.

* **`read_salmon_datapackage()` warns where it leaves out blank cells that have no column** (issue #167). A value with a comma and no double quotes, such as `Counts by stream, and year`, moves each later value of its row one column, and nothing showed it where the last cell of the row was blank. One warning for each such file now names the file and the rows. A comma at the end of each row gets the same warning, and the file is read as before. metasalmon has the same warning.

* **`read_salmon_datapackage()` stops where `tables.csv` has no `table_id` or no `file_name` column** (issue #168). A typing error in the header, such as `filename`, or a file that a spreadsheet program saved with semicolons for commas, gave a package with no tables and no message. The error now names the file and the column, as in metasalmon.

* **A rewrite no longer deletes a data file that `read_salmon_datapackage()` did not read** (hub item B-585, the metasalmonpy half of metasalmon's B-542, B-588 and B-652). That is the file of a `tables.csv` row with no `table_id`, of a resource with no `name` in `datapackage.json`, or of a row whose `file_name` the reader does not find, such as `data\b.csv` on Linux. The reader now warns and names the file of a row with no `table_id`. `write_salmon_datapackage()` and `create_sdp()` leave such a file on disk and say so, and with `prune=True` they stop and change no file. No table is written over such a file at a path that the writer chose, and on Linux and macOS a `file_name` with a backslash is such a path. A table that the caller takes out of a package is removed as before.

* **`write_sdp_semantic_closure()` stops where it cannot read `semantic_suggestions.csv`** (hub item B-627). With a byte that is not UTF-8 in the file, as a spreadsheet program can save it, or with a cell that has no column, the function read nothing from the file and said nothing. Each recorded reason became `REVIEW REQUIRED`, and a term that only the recorded search text finds was reported as an ontology gap. The error now names the file, the row and the column, and no file is changed. A byte that is not UTF-8 in a column that the function does not use, such as `label`, stops nothing. A file in UTF-16 stops it too, and stops `review_metadata()`: with only ASCII text, such a file was read as one with no decision.

* **`apply_salmon_dictionary()` gives whole-number codes in a column of decimals their labels** (hub item B-578). pandas reads the codes 1 and 2 as 1.0 and 2.0 where one cell of the column is blank. In a column whose `value_type` is `string`, the function compared the text `1.0` with the code `1`, so each value became missing, with a warning that it was not in the code list. A number is now compared by its plain text, as in metasalmon, so 100000 is `100000` too.

* **`write_sdp_sssom(overwrite=True)` no longer drops the mapping sets that a call does not write again** (hub item B-590). In a package with two mapping sets, a call with one of them left `mapping-sets.json` with that one only, with no message, and nothing read the file of the other any more. The other sets now stay in `mapping-sets.json`, their files are not changed, and a message names them. The call stops and changes no file where it cannot read the old `mapping-sets.json` or the file of a set that stays. It also stops for a `mapping-sets.json` that cannot be read when the call has every set, where a release up to 0.6.4 replaced the file: delete `mapping-sets.json` and write each set in one call. The help says how to take a set out. metasalmon has the same rule (hub item B-589).

## 0.6.4

Joint release with metasalmon 0.6.4. It repairs faults that lost data or changed it with no message, so update if you use 0.6.3 or an earlier release.

**What to check in the packages that you already have**

- **Data files:** earlier releases could lose the data file of a table when they wrote a package again, for example where two rows of `tables.csv` had one `table_id`. Compare the tables with your source.
- **Review decisions:** `create_sdp()` with `overwrite` lost the decisions in `semantic_suggestions.csv`. Look for them in a backup.
- **Files that another program wrote:** a comma at the end of each row moved the values into the wrong columns, and a carriage return in a cell with no quotes split the row. Read such a file again from its source.

The entries below have the details of each repair.

* **`create_sdp(overwrite=True)` no longer loses recorded review decisions** (issue #166). Releases up to 0.6.3 deleted or replaced a `semantic_suggestions.csv` with decisions and their reasons, and said nothing. Now a warning says where they are.
  - Where the call makes no new suggestions, such as with `seed_semantics=False`, the file stays as it is. The new metadata does not have the decisions. `review_semantics(pkg_path, include_filled=True)` shows them, and `apply_sdp_semantics()` writes them again.
  - Where it makes new ones, the old file is first saved as `semantic_suggestions-reviewed.csv`, or `semantic_suggestions-reviewed-2.csv` and so on where that name is taken. The new metadata does not have the decisions, so record them again where they still hold.
  - A file that can hide a decision is kept in the same way. That is a file that cannot be read in full, one where a row has too few or too many cells, one that another program saved with semicolons or with `Decision` in the header, and one with another line above its header, such as a title. Any other file with no decision is replaced or deleted as before.
  - `prune=True` still deletes the file. Its warning now also names a file that can hide a decision, and each saved `semantic_suggestions-reviewed.csv`.

  metasalmon has the same rule (metasalmon issue #371).

* **`prune=True` no longer deletes data files that nobody could read, with no message.** Where the `tables.csv` in a package is not UTF-8, is damaged or has no `file_name` column, releases up to 0.6.3 deleted each data file that the call did not write. One accent that Excel saved as Windows-1252 was enough. `write_salmon_datapackage()` and `create_sdp()` now stop, name the files that `tables.csv` lists and change nothing.
  - To keep the rows, save `tables.csv` as UTF-8 or repair it, read the package again, and give those tables to the call. If you do not want them, delete the files.
  - Where the encoding of `tables.csv` is not known, each file whose name is not ASCII counts as listed, because the names cannot be compared. Where `tables.csv` can be read, `prune=True` works as before.

  metasalmon has the same stop (hub item B-651). `PARITY.md` row 76 has the small differences. This is the `prune=True` half of hub item B-670.

* **The small example, 30 rows of Fraser coho, says which year `ANALYSIS_YR` gives, and names no wrong method.** The dictionary had "Brood/run year of escapement estimate" and no term, and these two years differ by several years for the same fish. It now has the text and the term of the larger example, `smn:returnYear`. `tables.csv` gave an aerial survey count as the method of the whole table, and no row has an aerial survey. That cell is now blank. If you copied `column_dictionary.csv` or `tables.csv` from the package, make the same two changes. metasalmon has the same change.

* **A carriage return in a cell with no quotes no longer splits a row into two** (hub item B-673, the metasalmonpy half of metasalmon's B-672). In releases up to 0.6.3, a data file from another program with the row `S1,x\ry,1`, where `\r` is a carriage return, gave the two rows `S1,x` and `y,1`, with no message. A file of 20,000 such rows gave 40,000. The cell is now read as it is, for data files and for the metadata CSV files, where the lines of the file end with a line feed. `write_eml_from_sdp()` and `publish_sdp_to_knb()` read the same rows when they compare the exact text of a data file.
  - A file whose lines end with a carriage return only, as on an old Mac, is read as before. So is a compressed file, such as `.csv.gz`, which can still have this fault.
  - This package and metasalmon write such a cell in quotes, and a cell in quotes was always read right. So only a file from another program can have the fault. If you read one with 0.6.3 or an earlier release and wrote the package again, take the data file from its source and write the package again.

* **`read_github_csv()` and `read_github_csv_dir()` keep each value under its own column where a row is longer than the header** (hub item B-667). For a file with the header `year,count` and the rows `2020,5,` and `2021,7,`, releases up to 0.6.3 gave `year` the values 5 and 7 and `count` no values, with no message. The rule is now that of `read_sdp_csv()` (B-650): cells that have no column are left out where all of them are empty, and the call stops with `pandas.errors.ParserError` where one has a value. The message names the file, and also the row where pandas or this package can tell it. An `index_col`, a `header` or `names` that you give keeps its effect.

* **`write_sdp_sssom()` no longer writes a list of names as the text of a Python list** (hub item B-662, the metasalmonpy half of metasalmon's B-661). With `creator_label=["Ann", "Bob"]` in the `metadata` of a mapping set, releases up to 0.6.3 wrote `['Ann', 'Bob']` as one name. A list in a cell of the mappings was written the same way. `None` was written as the name `None`, and `nan` as `nan`. A field that SSSOM does not have was left out with no message.
  - A field that SSSOM gives several values, such as `creator_label`, can now hold a list, a tuple, an array or a Series. `["Ann", "Bob"]` gives the same bytes as `"Ann|Bob"`, which always was right. `None` and `nan` in a list are left out.
  - These stop the call, and the message names the field: a second value in a field that takes one, a field with no value, a field that is not in SSSOM, a list of several values in a cell of the mappings, and an object that is not text, a number or a date. SSSOM has no field for a time of day, so a `datetime` that is not midnight stops too.
  - A number or a date is written as metasalmon writes it, so `100000.0` is `100000`. The bytes for a mapping set that comes from a file do not change, with one exception. A no-break space at the start or the end of a header value was lost, and now it stays, as in metasalmon.
  - The function checks the new files before it changes the package. Before, it replaced the files and then read them back, so a call that stopped could leave a mapping file that no reader accepts in the place of a good one.
  - Check each mapping set that you built in Python and wrote with an earlier release: look in its header and in its table for `['`, `('`, `[]`, `None`, `nan`, `<NA>`, `dtype:` and ` 00:00:00`. Write a set that has one of them again from its source.

* **A term whose label is the query now leads the search** (hub item B-605). `find_terms()` gave an `smn` or `gcdfo` term the same score for a label that is the query and for a definition that has its words. The source decided, so an `smn` term could lead a `gcdfo` term with that exact label. A column `rate` with the definition "Ocean mortality rate" got `smn:ExploitationRate` as its first suggestion, and now it gets `gcdfo:OceanMortalityRate`. metasalmon ranks this way already. `match_type` is `label_exact` for such a term, where it was `label`. A term that an entity search finds only by the first word of the query, such as "Stock" for "Stock Management Unit", ranks as before.

* **Strict validation compares every key of a field in `datapackage.json` with the dictionary** (hub item B-515). The specification lets a field entry repeat any column of `metadata/column_dictionary.csv`, and permits no other key. `validate_salmon_datapackage()` compared only the keys that this package writes. So a `unit_label` or a `column_role` that disagreed with the dictionary passed, and so did a key such as `note` or `format`. Each is now a warning, and an error under `require_iris=True`. A package that this package wrote has none of them, unless somebody added them by hand.

  - `set_sdp_column()` now also changes a `unit_label` or a `column_role` that a field entry has. It adds none.
  - `set_sdp_column(column_label=)` and the other setters of a column no longer stop with a `TypeError` where `resources` of `datapackage.json` is a number or a boolean.
  - sdp-0.2.0 had the method of a column in `method_iri` or `custom` of the field entry. The message for such a key says to run `migrate_sdp_methods()` first, because a rewrite would lose a method that is nowhere else.

  metasalmon makes the same change under B-514.

* **A comma at the end of each row no longer moves the values into the wrong columns** (hub item B-650). In releases up to 0.6.3, a data file with the header `site,count` and the rows `A,5,` and `B,6,` gave `site` the values 5 and 6 and `count` no values. The values A and B were gone, there was no warning, and a rewrite of the package kept the wrong table. In a wider table, a text column got the values of the column to its right, and a column of numbers could be empty in every row. Two commas at the end moved the values by two columns. The metadata CSV files had the same fault. This occurred where the first row below the header has more cells than the header. Excel does not write such a file, but a script or a text editor can.
  - The cells that have no column are now left out where all of them are empty. The file above gives `A,5` and `B,6`. This includes a file in which only a later row has such a cell, which stopped the read before.
  - Where one of these cells has a value, the read stops, because a value with a comma and no quotes moves the values after it. The error names the file, the row and the value. Before, `River, east,5` as the first row gave `site` the value `east`, and a later row such as `B,6,x` stopped the read with "Expected 2 fields in line 3, saw 3", which names no file. The class of the error is still `pandas.errors.ParserError`, which is a `ValueError`. In a compressed file, such as `.csv.gz`, any row with more cells than the header stops the read.
  - `write_eml_from_sdp()` and `publish_sdp_to_knb()` compare the exact text of a data file, so they still stop at a file with such a comma. They name the table and the row.
  - Check each package that you read from such a file and wrote again with 0.6.3 or an earlier release. The values of its first column are not in the package any more, and columns of numbers can be empty, so take the data file from its source and write the package again. A metadata CSV with such rows lost its first column too, which is `dataset_id` in most of them. Take that file from a backup.

  metasalmon has a different fault for such a file, and its repair is B-651.

* **`validate_salmon_datapackage()` checks the short names of an SSSOM mapping set** (hub item B-555, the metasalmonpy half of metasalmon's B-554). It compared only a full address in a mapping set with the list of `smn` and `gcdfo` terms, so `smn:NoSuchTerm` passed where `https://w3id.org/smn/NoSuchTerm` was refused. A short name (CURIE) is now read as the address that the `curie_map` of its set, or a built-in prefix of SSSOM, gives it. The message shows both. A package that passed before can now be refused under `require_iris=True`.

  - An invented term, or another spelling of a real one, is a warning, and an error under `require_iris=True`. A retired term is a warning in both modes.
  - A prefix with the wrong address of the terms is one finding, whatever the number of mappings, and the message gives the address to write. This covers another spelling (`http://w3id.org/smn/`), the address without its last character (`https://w3id.org/smn`), and an address such as `https://w3id.org/smn/terms#`. It is a warning, and an error under `require_iris=True`. An invented term behind such a prefix still has its own finding.
  - A `predicate_id` in the SKOS namespace that SKOS does not have, such as `skos:totallySameMatch`, is a warning in both modes. This is so for a full address too.

  To correct a set, change the short name that the message shows, or the address of the prefix in `curie_map` where the message names the prefix. Then write every mapping set of the package again in one call, `write_sdp_sssom(path, ["a.sssom.tsv", "b.sssom.tsv"], overwrite=True)`. A set that the call does not name leaves `mapping-sets.json`, and validation no longer reads it. Validation itself changes no file, and `verify_sdp_semantic_iris()` still requests full addresses only.

* **`write_salmon_datapackage()` no longer loses a data file where two rows of `tables.csv` have one `table_id`** (hub item B-539). Release 0.6.3 and the releases before it lost data this way. A copied row whose id was not changed gives `tables.csv` two rows such as `a,data/a.csv` and `a,data/b.csv`. `read_salmon_datapackage()` returned one table `a` with the rows of `data/b.csv`, and said nothing. A rewrite of what it returned then put those rows in `data/a.csv` and removed `data/b.csv`, so the rows that `data/a.csv` had were gone.
  - `write_salmon_datapackage()` now stops, and changes no file, where a table that you give data for has more than one row in `table_meta`. `a` and `a ` are one id, because a reader trims the space. The message says what to do. Where the rows name two files or more, give each row its own `table_id`. Where they name one file and are equal in every other column, they are copies of one row: compare the package with a backup, then keep one of them. Where they name one file and differ in another column, they are the rows of two tables, and the message names the columns. A repeated id that you give no data for is written as before.
  - `read_salmon_datapackage()` returns what it did, and now warns. The warning names the id, the file whose rows the table holds, and the file whose rows it does not hold. `validate_salmon_datapackage()` refuses a repeated `table_id` as before, and gives this warning too.
  - Check each package that you read and wrote again with 0.6.3 or an earlier release. One that lost rows this way has two rows in `tables.csv` with the same `table_id` and the same `file_name`. Nothing in the package can bring the lost rows back: take the data file from a backup, or make it again from its source. Then give each row its own `table_id` and `file_name`, and write the package again.

  metasalmon makes the same change under B-538.

* **A data file with one column keeps its blank rows** (hub item B-541). metasalmon writes a missing value in such a file as an empty line, and `read_salmon_datapackage()` skipped empty lines. So a table with the rows A, missing and B came back as A and B, and a table of three missing values came back with no rows. In a file with one column, each line below the header is now a row. A blank line above the header is still no row. An empty line at the end of the file is a row too, because metasalmon writes exactly that for a missing value in the last row. So a file with one column that you made yourself, and that ends with an empty line, now has one more row, with a missing value. A file with more columns is read as before. In a file that metasalmonpy wrote, a missing value is `""` and was kept before. A text of only spaces was lost there, and is now a row with a missing value. `write_eml_from_sdp()` counts the rows the same way. metasalmon makes the same change under B-540.

* **A file of a package that is not UTF-8 is named in the error** (hub item B-544). Excel saves Windows-1252 text with the file type "CSV (Comma delimited)". With an accent in such a file, `read_salmon_datapackage()` stopped with "'utf-8' codec can't decode byte 0xe8 in position 4", which names no file. It still stops, and the error now names the file, the column and the row, shows the text with the byte as its code, such as `Rivi<e8>re`, and says to save the file as UTF-8. In Excel, that is the file type "CSV UTF-8 (Comma delimited)".
  - This covers the four metadata CSVs, the data files, `semantic_suggestions.csv`, and `datapackage.json`, where the message gives the line. Each function that reads them has it, such as `validate_salmon_datapackage()`, `review_metadata()` and the `set_sdp_*()` functions.
  - The error is the new class `InvalidUTF8Error`. It is a `ValueError` and a `UnicodeError`, as the old error was. It is not a `UnicodeDecodeError`, so code that catches that class by name has to change.
  - Such a byte in the label of a suggestion in `semantic_suggestions.csv` no longer stops `review_metadata()`. One in a column that it uses, such as `table_id`, `decision` or `decision_reason`, does. `review_semantics()`, `semantic_suggestions()`, `apply_sdp_semantics()` and `write_semantic_review_packet()` still stop for such a byte in any column of that file.
  - `write_salmon_datapackage(prune=True)` deletes `semantic_suggestions.csv`, and warns where the file records review decisions. It said nothing where the file has such a byte, so the decisions were lost without a word. It now warns there too.

  The other halves in metasalmon are B-543 and B-587.

* **`write_salmon_datapackage()` and `create_sdp()` warn where a time loses its fraction of a second** (hub item B-547). A time of 10:00:10.75 is written as `10:00:10`: the fraction is cut, and the seconds are not rounded. The writer said nothing. A data file that had the fraction lost it when the package was read and written again. The data files are written as before, byte for byte. One warning for each call now names each table and column with such times, for a datetime column with or without a time zone and for an `object` column that holds datetimes. A time up to a millionth of a second above a whole second gives no warning. To keep the fraction, give it in a column of its own, as text or as a number. pandas' own warning "Discarding nonzero nanoseconds in conversion" no longer comes when a package is written. metasalmon makes the same change under B-546.

* **A term search for a property no longer gives a measurement method** (hub item B-511). `find_terms("fork length", role="property")` on smn and gcdfo gave `smn:FishForkLengthMeasurementMethod` first and four methods in six rows. It now gives `smn:forkLength` first, then `smn:ForkLengthMeasurement`. The cause was the word "length" in the name of the method.

  - An smn term with the type `sosa:Procedure` has no `property` in its `role_hints`, unless it also has the type `sosa:ObservableProperty` or `sosa:Property`. In smn this changes five terms, the five length measurement methods. gcdfo is unchanged, because none of its methods had that hint.
  - `suggest_semantics()` no longer suggests these methods for `property_iri`, and the review of suggestions refuses one that is offered there.
  - A property search whose words only a method has, such as "field method", now finds nothing in smn and gcdfo.
  - Searches for a method or a constraint give the same terms in the same order.
  - A pinned smn release 0.0.1 or 0.0.2 still gives the methods as properties, because those releases type them as classes and not as procedures. The releases 0.0.3 to 0.0.5 change in the same way as the modules.

  metasalmon makes the same change under B-510.

* **A vocabulary address that answers with something else no longer stands for the vocabulary** (hub item B-525). An address of `smn` or `gcdfo` can answer HTTP 200 with only the header of the ontology, with a web page, or with the file of the other vocabulary. A document is now the vocabulary when it has at least one term in the namespace of the vocabulary and, if it declares an ontology, declares one in that namespace. Nothing is kept of another answer as the vocabulary, so the next call asks again.

  - `validate_salmon_datapackage()` read the header, or the file of the other vocabulary, as the vocabulary for the rest of the session. It refused a real method such as `gcdfo:AerialSurveyCount` with "the gcdfo vocabulary was read and does not declare it". It now says that the method was not checked, and why. That is a warning, and an error under `require_iris=True`.
  - `find_terms()` searched the file of the other vocabulary and reported a success. The published `gcdfo` file has 38 `smn` terms and the published `smn` file has one `gcdfo` term, so only those could be found. The source now has `status="error"` with the reason, and the usual warning that the lookup was incomplete. It also took a header that is written as more than one element for a term. `find_terms()` already refused a web page, and a header that is written as one element.

  metasalmon makes the same change under B-524.

* **`find_terms()` gives an `smn` term the same roles when it reads `smn` from the file at its root** (hub item B-528). A search reads that file only when it cannot read the modules of `smn`. It was read by the reader of `gcdfo`, which takes most roles from statements that only `gcdfo` makes. Of the 151 terms in smn 0.0.5, 18 had the roles that the modules give them, and a search for the variable "total length measurement" found nothing. The file is now read by the reader of a pinned `smn` release, 148 of the 151 terms have the same roles, and that search finds `smn:TotalLengthMeasurement`. The other three are `smn:GeographicFeature`, which has no entity role there, and `smn:YearBasis` and `smn:AgeNotation`, which have a constraint role there. metasalmon makes the same change under B-527.

* The message about a contact of `dataset.csv` that `datapackage.json` does not carry names the columns that the contact is built from, such as `contact_name and contact_email` (hub item B-528). It named a column `contact`, which `dataset.csv` does not have. The help of `review_metadata()` names two more things that it does not list and that strict validation refuses: the `term_iri` of a code in a `sosa:usedProcedure` column that the published vocabulary refuses, and a `method_iri` or such a `term_iri` in a vocabulary that is neither `smn` nor `gcdfo`.

* **A package from metasalmon with a number such as 1.4748 is no longer refused** (hub item B-584, the metasalmonpy half of metasalmon's B-583). metasalmon writes a data file with `readr::write_csv()`, which writes a few numbers with 17 significant digits: 1.4748 as `1.4748000000000001`, and 427.7988 as `427.79880000000003`. In a test it did so for 59 of 30,000 numbers with four to six decimals, so a long column of coordinates nearly always has one. Only the shortest text of a number was accepted. So `validate_salmon_datapackage()` refused the package and said that the values are beyond exact numeric precision, and `read_salmon_datapackage()` gave the whole column as text. Of 60 packages that metasalmon wrote with latitudes, longitudes and ratios, 43 were refused, and each one with 1,000 rows or more was. All 60 are now valid, and each number is the one that metasalmon wrote.

  - A number is accepted when the file holds it with 15, 16 or 17 significant digits. `1.4748000000000001` is read as 1.4748, and `0.10000000000000001` as 0.1. This is also so for a code of a number column in `metadata/codes.csv`.
  - A text that is not the number with 15, 16 or 17 digits is refused as before. `0.12345678901234567` is read as 0.12345678901234566, so its last digit is lost.
  - A whole number from 2^53 (9007199254740992) without an exponent is refused as before, unless the file has every digit of the number that Python holds. Such a number can be a tag number, where each digit counts. `9007199254740993` and `90071992547409900` are refused. With an exponent, as in `2.5147923949627514e17`, the text is a measurement and is accepted. metasalmon writes some whole numbers that large with zeros in place of the last digits, so a column of them can still be refused, by both packages. The last few whole numbers below a power of ten, such as `9999999999999998`, are also refused, although Python holds them exactly (hub item B-593).
  - The code of a `sosa:usedProcedure` column has to be the shortest text of the number in `metadata/codes.csv`: `1.4748`, and not `1.4748000000000001`. `validate_sdp_observation_structures()` and `extract_sdp_observations()` accepted the long text before, when the data file had the same text, and now refuse it, as `validate_salmon_datapackage()` did. metasalmon asks for the same.

* **`suggest_semantics()` searches for the term of a measurement column by its definition and by its name** (hub item B-602). It used only the definition where there was one, so `exploitation_rate` with the definition "Proportion of the run that was caught" did not find the exploitation rate. It now searches for the label too, or for the name where there is no label, and keeps the best matches of both within `max_per_role`. This is for `term_iri`; the other fields are searched as before.

  - The `retrieval_query` of a suggestion says which search found it. `search_query` is still the query that the definition gives, and the `target_query_basis` of such a column is `definition_and_name`.
  - `write_semantic_review_packet()` does the same.
  - This sends one more search for each such column, so twice as many for `term_iri`. There is no second search where the name gives the same query as the definition.
  - A match for the name counts only when its label has a word of the name, singular or plural. So `esc` does not bring in "Escapement", and a short name such as `fl` changes nothing.
  - On two sets of test columns, with smn and gcdfo only, the right term came first for 21 of 37, where it came first for 8, and for 19 of 28, where it came first for 7. The columns were written for the test, so this is a guide.
  - A name that is one common word can still displace the right term, where the definition is not the label of a term.

  metasalmon makes the same change under B-601.

* **`suggest_semantics()` searches a controlled column for what the column is, as metasalmon does** (hub item B-598). This covers categorical columns and the attribute columns that name a species, a stock, a place, a life stage and the like. Each was searched with its whole description, always as a `variable`. So on a new package, `create_sdp()` searched for the text "MISSING DESCRIPTION: define what 'sex' means in table ...", and a species column could only find variables.

  - A placeholder text (`MISSING DESCRIPTION`, `MISSING METADATA` or `REVIEW REQUIRED`) is never the query. The label or the column name is.
  - A column that names a species, a stock, a place, a life stage, an origin, a run, a gear or a method is searched with short words for that, and in the role that fits: `entity`, `constraint` or `method`. `species_code` searches for the entity "species". The `target_sdp_field` is still `term_iri`.
  - `lifeStage`, `LIFE_STAGE` and `life_stage` give the same query. A `WATERBODY` column is searched as a place.
  - An attribute column that names a place, such as `site_name`, now has suggestions. It had none.

  The suggestions for such columns change. To get them for a package that you already have, run `suggest_semantics()` on its dictionary, because `create_sdp(overwrite=True)` starts the descriptions afresh. metasalmonpy still searches a categorical column that has no code list, and metasalmon does not (hub item B-600). The query of a measurement column is unchanged.

* The semantic review guide shows how to load definitions from a table of terms and definitions, and the help of `apply_salmon_dictionary()` says that it needs an SDP dictionary and never changes a package.

* **The NuSEDS crosswalks carry four more code values** (hub item B-439, the metasalmonpy half of metasalmon's B-438). The PSF cleaned NuSEDS release ([doi:10.5281/zenodo.19959144](https://doi.org/10.5281/zenodo.19959144)) holds four values that the three crosswalks did not list. The rows and their strings are the same as metasalmon's.
  - `nuseds_estimate_method_crosswalk()` maps `Fence Count` to `gcdfo:FixedStationTally`, as it maps `Fixed Site Census`. `create_sdp()` therefore fills a blank `term_iri` for that code in an estimate-method column.
  - `nuseds_estimate_method_crosswalk()` lists `Aerial Survey` without a term, because `gcdfo:AerialSurveyCount` is an enumeration method, not an estimate method.
  - `nuseds_estimate_classification_crosswalk()` lists `NO SURVEY` without a term, as it lists `NO SURVEY THIS YEAR`: both mark the absence of an observation.
  - `nuseds_enumeration_method_crosswalk()` lists `Net` without a term, because the value names no documented gear or procedure.

* **A whole measured quantity is no longer offered as its own property** (hub item B-464, the metasalmonpy half of metasalmon's B-119, metasalmon pull request #311). For "spawner abundance", `find_terms(role="property")` returned `gcdfo:SpawnerAbundance` and `find_terms(role="variable")` did not. The term is the whole quantity, and the property is only the characteristic measured (hub question Q9, ruled 2026-12-23). The variable search now returns `gcdfo:SpawnerAbundance` first, for "spawner abundance" and "spawner count", and the property search returns `smn:Abundance` first. A drafted spawner count gets the same two terms.

  - **A gcdfo term that descends from IAO's "measurement datum" is a variable.** The variable search gains 26 terms and loses none, so "survival" and "mortality rate" now find gcdfo's survival and mortality terms. gcdfo's mortality, exploitation and survival terms are found only when the query names one and no count or abundance, so "total catch" and "catch count" do not find a mortality rate whose definition mentions a catch. smn's terms keep the roles that the words in their names, types and parents give them. Its length measurements, such as `smn:TotalLengthMeasurement`, are still found as both a variable and a property.
  - **`gcdfo:SpawnerAbundance` is never a property**, although gcdfo 0.0.9 marks it as one.
  - **Four gcdfo terms are both**, because gcdfo uses them as the property of a status metric: `gcdfo:SpawnerAbundanceTrend`, `gcdfo:SpawnerAbundanceChange`, `gcdfo:SpawnerAbundancePercentile` and `gcdfo:RelativeSpawnerAbundance`. When the query names a count, a number, an abundance or spawners they rank lower as a property, so "spawner abundance trend" leads with `smn:Abundance` and has the trend class second. For "trend", "percent change" and "percentile" the class that the metric uses comes first.
  - **A search for a count ranks smn and gcdfo terms by how well they match.** A variable or property search whose query names a count, a number, an abundance or spawners now scores the match as metasalmon does, and its `match_type` says how the term matched, such as `label_exact`. A property search for a count matches any word of the query instead of every word, because `smn:Abundance` does not name an animal. Words such as "of" and "per" do not count as a match, and a query that names a rate, such as "spawner mortality rate", still has to match every word. `benchmark_term_ranking_fixtures()` now adds a candidate's `backend_score` to its score, as metasalmon does.
  - **The property search leaves out ontology relations**, such as `smn:catchYear`. The semantic review already refused one in every slot.
  - **`role_hints`** for the 26 terms now has `variable`, and `variable|property` for those four. The semantic review reads it, so it no longer refuses `gcdfo:SpawnerAbundance` as a column's term, and no longer accepts it as the property.
  - **`role` is read without regard to case or surrounding spaces.** `find_terms(role="Property")` searched every smn and gcdfo term, so it still returned `gcdfo:SpawnerAbundance`.

  **Choose the property of a catch, an escapement, recruits, a long-term trend or a rate yourself.** In smn and gcdfo, `find_terms(role="property")` finds nothing for "catch", "escapement", "recruits", "long-term trend", "exploitation rate", "mortality rate" or "survival", nor for a rate of spawners. For the first two it used to return `smn:catchYear` and `gcdfo:SpawnerAbundance`, which are not their properties. For a catch, an escapement or recruits the right property is `smn:Abundance`, and for a long-term trend it is `gcdfo:SpawnerAbundanceTrend`. metasalmon leads those searches with an unrelated term instead (hub items B-467 and B-468). For "number of spawners", "number of fish" and "fish count" the first result is an unrelated term, so search "spawner count" or choose `smn:Abundance` yourself. Choose the term of a catch total yourself too: `find_terms(role="variable")` finds nothing in smn and gcdfo for "total catch", for which metasalmon leads with `smn:CatchAbundance`.

  PARITY.md row 32 has the differences from metasalmon. One changes a common search: with the default sources metasalmon leads the property search for "spawner count" with ZOOMA's "foam row count", and metasalmonpy leads it with `smn:Abundance`.

* **`metasalmonpy.scripts.add_exec_summary` is no longer installed.** It was a script from another project: it edited a file that this repository does not have, so importing it raised `FileNotFoundError`. Six internal helpers that nothing called went with it, and no function of the package behaves differently.

* **Five names and one file that nothing used are gone.** None was exported from `metasalmonpy` itself, and no function of the package behaves differently.

  - `sdp_schema.sdp_profile_uri()` and `sdp_schema.sdp_rules_uri()`: read `profile_uri` and `rules_uri` from the result of `sdp_schema.load_sdp_schema()`.
  - `package_io.SDP_PROFILE_URL` and `package_io.SDP_RULES_URL`: the same two names in `sdp_schema` stay.
  - `llm_review.AUTO_APPLY_ROLES`.
  - `data/custom-gpt-prompt.md`, instructions for a Custom GPT. metasalmon no longer ships one.

  The docstring of `dwc_dp_build_descriptor()` now says that `python` is ignored.

* **`create_sdp()` no longer reads a number or a time of day as a date of the temporal coverage** (hub item B-606, found by a fuzz of both packages on 2026-12-30). The columns for `temporal_start` and `temporal_end` are chosen by name, and every one was read as text with `pd.to_datetime()`. The coverage now reads a date or datetime column, and a text column whose values are spelled `2001-05-06`, `05/06/2001` (month first), `2001/05/06`, `06-May-2001` or `06-May-01`, with or without a time after the date. The docstring of `create_sdp()` says so.

  - A number column gives no date, whatever its name. `survey_count` with 1200 and 1500 gave the years 1200 to 1500.
  - A negative number in such a column stopped `create_sdp()` with "year -110 is out of range". So did text with two UTC offsets, with "Mixed timezones detected".
  - A time of day such as "12:30" gave the day on which the package was built. It gives nothing.
  - A day-first date such as "25/12/2001" gives no coverage, because `03/04/2001` could not be told from a month-first date. Other spellings that pandas can read, such as "May 6, 2001", give none either.
  - **A table whose only time column is a year number gets 1 January of its earliest year to 31 December of its latest** (hub item B-622, ruled by Brett on 2026-12-30). It got 1 January of both years. A year column has a name that says year (`year`, `brood_year`, `RETURN_YR`, `broodyear`), values that are all whole numbers from 1800 to 2500, and the role `temporal`. `yearly_catch`, `year_id` and `process_year` give nothing. A table that has a date keeps the coverage of its dates, where a year column beside the dates used to widen it.

  metasalmon makes the same changes under B-607 and B-615, where a date held as text and a year column gave no coverage at all.

* **`create_sdp()` writes a nullable float column that holds a missing value** (hub item B-608). A `Float64` or `Float32` column with `pd.NA`, which `DataFrame.convert_dtypes()` makes, stopped it with "boolean value of NA is ambiguous".

* **`apply_salmon_dictionary()` reads a boolean column and no longer tests whether a value is truthy** (hub item B-609). For a column declared `boolean`:

  - The text "FALSE" was `True`, as was every text that is not empty. Text is now read with the spellings the package reader accepts: `TRUE`, `true`, `True`, `T`, `t` and `1`, and the same for false.
  - A missing value was `False` in a column of objects and `True` in a column of floats. It stays missing, and the column is then pandas' nullable `boolean`. With nothing missing it is `bool`, as before.
  - A nullable `boolean` column with `pd.NA` stopped with "cannot convert float NaN to bool". It is kept.
  - A present value that is no boolean, such as "yes", is named in the error. Under `strict=False` the column is kept as text.

  metasalmon: B-610.

* **`suggest_semantics()` names the column that a `search_fn` left out** (hub item B-611). An answer with no `source`, `ontology`, `label` or `iri` column raised `KeyError`. metasalmon: B-612.

* **`find_terms()` refuses a query that is not one text value, by name** (hub item B-613). A number is searched as its text, a missing value is no search, and a list, a tuple or bytes raise `ValueError`. They raised `AttributeError` or `TypeError`, or searched for nothing. metasalmon: B-614.

* **`validate_salmon_datapackage()` checks every rule the specification declares** (hub item B-463, the metasalmonpy half of metasalmon's B-48, metasalmon pull request #312). It now runs one check for each rule id in the bundled `sdp.rules.yaml`, read without PyYAML. An error from a rule carries the rule's id in its `sdp_rule_ids` attribute. Each such error is still a `ValueError`. A package that passed before can now be refused:

  - A dictionary with a `categorical` column needs a `metadata/codes.csv`.
  - A `codes.csv` row needs a `code_value`, or a `vocabulary_iri`. `create_sdp()` wrote rows with neither for blank text, up to 0.6.3: delete such a row.
  - A `tables.csv` `file_name` must stay inside the package. An absolute path, a `..` segment, a URL or a link that leads outside is refused. `read_salmon_datapackage()` no longer reads the file at an absolute path. It must also be the path of the file: a bare `sites.csv` for a file at `data/sites.csv` passed before and is now refused, and the message gives the path to write.
  - `datapackage.json` must agree with the metadata CSVs. A difference is a warning, and an error under `require_iris=True`. A table's label or description, a date of the temporal coverage or a semantic IRI that `datapackage.json` does not have at all is not reported. After you edit the CSVs by hand, read the package with `read_salmon_datapackage()` and write it back with `write_salmon_datapackage(overwrite=True)`. As before, that write puts a data file from outside `data/` into `data/` without its folder. It stops where that would replace a file that `tables.csv` does not list (hub item B-489). It fills an empty description or `observation_unit` with a `MISSING` note, which strict validation refuses until you replace it. It also fills an empty title or `table_label` with a text made from the id, which passes. If the writer cannot write your license, the message names what it accepts: CC-BY-4.0, MIT, Open Government Licence - Canada, or the URL of the license text. `apply_sdp_semantics()` and the `set_sdp_*()` functions already keep the two in step.
  - A table's `method_iri`, and each `term_iri` in a `sosa:usedProcedure` code column, must reach a resource typed `sosa:Procedure` by zero or more `skos:broader` steps in the published `smn` or `gcdfo`. So must a `protocol_iri` in either vocabulary, in `tables.csv` or `dataset.csv`. A path through an OWL class does not count, and neither does a Hyatt estimate type. The three failures have their own messages: the term is absent from its vocabulary, it reaches no procedure, or it was not checked. The first two are errors. The third is a warning, and an error under `require_iris=True`.
  - A `method_iri` value in `column_dictionary.csv` is refused, because nothing reads it there. `migrate_sdp_methods()` moves it where all the measurement columns of a table have the same one. Otherwise, split the table so that each part has one method, or record the methods in a `sosa:usedProcedure` code column.
  - The codes of a boolean column of procedures must be written `TRUE` and `FALSE`. The writer writes a Python `True` that way only in a column of dtype `bool` or `boolean`, so in a column that also holds text codes, pass the text `"TRUE"`.
  - A `statistical_modifier_iri` in `smn` or `gcdfo` must reach an `iop:StatisticalModifier` the same way, and one that was not checked because the vocabulary could not be read is an error under `require_iris=True`. One from another vocabulary is reported as not checked and accepted.

  Validating a package that names a method or a statistical modifier now reads those vocabularies from w3id.org, once per session. If one cannot be read, the next validation tries again. If a search already downloaded `gcdfo` in the session, validation then uses that copy, with a warning. A connection that gets no answer is given up after ten seconds, but a host is tried at each of its IP addresses, so a firewall that drops packets can hold a validation up for a minute or more. `write_eml_from_sdp()` and `publish_sdp_to_knb()` run strict validation, so they need that connection too, and they refuse a method outside `smn` and `gcdfo`. A `protocol_iri` outside the two is still accepted, with a warning that it was not checked.

  If you select another schema release, a rule in it that this version does not check, or a schema that this version cannot understand, is a warning, and an error under `require_iris=True`. With the default source, `auto`, validation uses the bundled schema in place of one that it cannot fetch or read. With `METASALMONPY_SDP_SCHEMA_SOURCE=remote` it stops with an `SdpSchemaError` instead.

  Three more changes that you may see. `read_salmon_datapackage()` on a package with only `datapackage.json` refuses a part of the wrong JSON type, such as a column title that is not text or a `licenses` that is not a list of objects, and it reads `"required": "true"` and `"required": 1` as not required. When w3id.org does not serve `gcdfo`, `find_terms()` and validation try its copy on dfo-pacific-science.github.io. `validate_dictionary()` needs the schema you select, so with `METASALMONPY_SDP_SCHEMA_SOURCE=remote` and no network it stops with an `SdpSchemaError`.

  No shape of `datapackage.json` now stops validation with an `AttributeError` or a `TypeError`. metasalmon still stops on a few that this package reports as a warning (PARITY.md row 67).

* **`validate_salmon_datapackage()` knows which `smn` and `gcdfo` terms exist** (hub item B-462, the metasalmonpy half of metasalmon's B-461, metasalmon pull request #321). `https://w3id.org/smn/<name>` and `https://w3id.org/gcdfo/salmon#<name>` answer HTTP 200 for any name, so `verify_sdp_semantic_iris()` cannot tell a term from an invented one. The semantic review guide of this package showed `https://w3id.org/smn/SpawnerAbundance`, which does not exist. Validation now compares every selected semantic IRI with a list of the two vocabularies' terms that ships with the package, and makes no request to do it. The list is metasalmon's, byte for byte. It is built from smn 0.0.5, and from gcdfo 0.0.9 with its main branch at commit `8dbc76e`. A package that passed before can now be refused:

  - An IRI in either vocabulary that names no term in the list is a warning, and an error under `require_iris=True`. The message names the cell, the IRI and the version that the list was built from. `write_eml_from_sdp()` and `publish_sdp_to_knb()` run strict validation, so they refuse it too.
  - Another spelling of a real term is treated the same: `http://` for `https://`, another letter case, `smn#Stock`, `gcdfo#ConservationUnit` for `gcdfo/salmon#ConservationUnit`, a trailing slash, a percent-encoded letter or the CURIE `smn:Stock`. The message gives the exact IRI to write. Where the term is retired, the message says so, and says where the term is now if the other vocabulary has it.
  - A term that its vocabulary has deprecated or removed is a warning in both modes.
  - Four fields are the exception to the three points above, because validation also holds them to the published vocabulary where it can be read (hub item B-463): a table's `method_iri`, a `protocol_iri` or a `statistical_modifier_iri` in either vocabulary, and the `term_iri` of a code in a `sosa:usedProcedure` column. An IRI there that the vocabulary does not declare is an error in both modes, as it was before this change, whether the term is invented or retired. The message now ends with what the list says: the version of the list, that the term is retired, or the exact IRI to write. For a code it now gives the row's number in `codes.csv`; it gave the row's number among the codes of the procedure columns.
  - `review_metadata()` lists the first two in the `*_iri` fields that a `set_sdp_*()` call writes, with what validation says about each.

  The list is a snapshot. A term that a vocabulary gains after the list was built is refused until metasalmonpy ships a new list, and the message says so. The address of an ontology, of a version of it or of a path below its namespace, such as `https://w3id.org/smn/modules/01-entity-systematics`, is not compared. A reviewed-selections ledger or a `metadata/semantic_vocabulary.csv` that cannot be read is not compared, and a warning says so. A ledger also cannot be read where the package has an EML mapping sidecar and PyYAML is not installed, so install `metasalmonpy[eml]` to check it. In these two files, a row with more fields than the header is compared, and a warning names its line, and a byte that is not UTF-8 matters only in the `iri` column. PARITY.md row 69 has the differences from metasalmon. The rules that ask whether a method or a statistical modifier is of the right type still read the published vocabulary from w3id.org, so validation as a whole still needs a network for a package that names one. `verify_sdp_semantic_iris()` still asks only whether an address answers. It reads the same cells as validation, so it changes in three ways. It reads those two kinds of row, where it missed the IRI or stopped. It no longer trims a no-break space, a form feed or a vertical tab from around an IRI, and neither does metasalmon. Without PyYAML, it no longer stops on an EML mapping sidecar in a package that has no ledger. The guide now shows `https://w3id.org/gcdfo/salmon#SpawnerAbundance`, a real term, where it showed one that does not exist.

* `write_salmon_datapackage(overwrite=True)` keeps the declaration of the observation structures in `datapackage.json` (hub item B-463, the metasalmonpy half of metasalmon's B-48). It kept the files under `metadata/structure/` and dropped their declaration, so `validate_salmon_datapackage()` then refused the package. A rewrite also repairs a package that lost the declaration this way. The rewrite now keeps the top-level keys that you added to `datapackage.json`, such as `sources`, unless `dataset.csv` has a value in a column of that name or the old file describes another dataset, which gives a warning. A top-level `creator` or `license` is not kept, because both come from `dataset.csv`. A `resources` entry that is not a table is still left out, now with a warning, because the SDP profile accepts only tables there. If the old `datapackage.json` cannot be read, a warning says that your additions are lost. `prune=True` still removes everything.

* **`write_salmon_datapackage()` stops when two tables with different data would be written to one file** (hub item B-463). It puts a `file_name` outside `data/` into `data/` without its folder, so `2019/sites.csv` and `2020/sites.csv` both became `data/sites.csv`: the second table replaced the first, and both original files were deleted. The writer now stops before it writes anything and names the two tables. Give each table its own `file_name` under `data/`, such as `data/2019/sites.csv`, in the `table_meta` that you pass, or move the files and change `tables.csv`. Two tables can still share a file where both would write the same bytes to it. A `file_name` that starts with `./data/` now keeps its folder, as in metasalmon.

* **`write_salmon_datapackage()` no longer loses a table on macOS when file names differ only in case** (hub item B-488, the metasalmonpy half of metasalmon's B-484). macOS ignores case by default. A `file_name` changed from `data/s1.csv` to `data/S1.csv` had the writer write the file and then delete it as one that is no longer declared, and two tables at `data/a.csv` and `data/A.csv` were written to one file. The first now keeps its data, and the second stops the writer before it writes anything, unless both tables hold the same data. If you wrote a package with two such names on macOS, check its data files, because validation can accept a package in which two tables became one. Python already takes two such paths for one on Windows. The warning about a removed data file now names only a file that is gone. An old file that the writer cannot delete is named in a warning of its own, where it stopped the call after the package was written.

* **`write_salmon_datapackage(overwrite=True)` stops before a path that it chose itself replaces a file that `tables.csv` does not list** (hub item B-489, the metasalmonpy half of metasalmon's B-485). It writes `raw/s1.csv` as `data/s1.csv`, and a table with no `file_name` as `data/<table_id>.csv`. A file of your own at that path was replaced without a message. The writer now names the table and the file, and changes nothing. It still writes over a path that you give under `data/` yourself, and over a file that already holds the same data, and `prune` still deletes what you ask it to delete. A `file_name` column that is blank in every row, as `pd.read_csv()` gives it, or that is a categorical, no longer stops the writer with a `TypeError`.

* **`write_salmon_datapackage(prune=True)` no longer empties the package when a `file_name` is `data/.`** (hub item B-489). It already refused `data/s1/`, and now refuses each `file_name` that ends in `/.` too.

* **`write_salmon_datapackage()` and `create_sdp()` write a package into the current folder** (hub item B-491). With `path="."`, which is the default of `write_salmon_datapackage()`, the writer stopped with "Atomic SDP metadata directory  does not exist." With `prune=True` it stopped only after it had deleted every file in the folder. `set_sdp_dataset()`, `set_sdp_table()`, `set_sdp_column()`, `apply_sdp_semantics()` and `ingest_semantic_assessments()` stopped with the same message, and now work there too. `set_sdp_code()` worked there, but where `metadata/` was a link to a folder outside the package it changed the `codes.csv` in that folder. It now refuses, as it does with a full path. metasalmon did not do this.

* **`write_salmon_datapackage(overwrite=True)` no longer deletes the data file of a table that you list but give no data for** (hub item B-493, the metasalmonpy half of metasalmon's B-492). After you read a package of two tables, a call with the data of one and the unchanged `tables` deleted the file of the other, and the message said that it was no longer declared. A space in a `table_id`, or in the name of a resource, had the same effect. The file now stays, a message names it, and `datapackage.json` still describes the table. With no `file_name`, the table gets the path on disk. The writer stops, and changes nothing, in four cases:
  - Another table would be written over that file, unless both hold the same data.
  - The `file_name` of the table with no data is not that of its file.
  - The table has no file of its own, and its `file_name` is a file that another table has just left.
  - A new table has no data and no file, and the call would delete the file of a table that you no longer list. That can be one table with a new id.

  To remove a table, take its rows out of `tables`, the dictionary and `codes`. Where `tables.csv` on disk already lists two tables at one file, a call with the data of one of them still replaces it, and validation still warns about the other. `prune=True` still deletes the file.

* **`write_salmon_datapackage(prune=True)` deletes the old files only when the new package is in place** (hub item B-496, the metasalmonpy half of metasalmon's B-494). It deleted them first. A full disk, or a path that the disk cannot hold, such as `data/b.csv/a.csv` beside `data/b.csv`, then left nothing. Now a failed write leaves the package as it was. The disk needs room for the old and the new package at the same time. A folder that you cannot change now stops the write. So does a disk that cannot rename a folder, which can happen where the package is a part of a Docker image. Write the package to a new folder there.

* **`tables.csv` gives a folder the name that it has on disk, on macOS and Windows** (hub item B-496, the metasalmonpy half of metasalmon's B-495). Those systems take `data/Sub` and `data/sub` for one folder. A move from one to the other left the old name on disk and put the new one in `tables.csv`, so a copy of the package could not be read on Linux. The writer now keeps the name on disk of a folder under `data/`, and a message says so. With `prune=True` no old folder stays, so the first table in `resources` with the folder gives its name.

* A table whose `table_id` has a slash and that has no `file_name` keeps the folder of its id, as in metasalmon (hub item B-489). `raw/x` was written to `data/x.csv`, and now goes to `data/raw/x.csv`. Two ids that differ only in the folder, such as `2019/sites` and `2020/sites`, no longer get one path.

* A space before or after a `table_id` or `dataset_id` in a dictionary that you build in memory no longer leaves the columns of the table out of `datapackage.json` (hub item B-489). `write_salmon_datapackage()` dropped them without a message, although a read and a rewrite of the same package listed them.

* **A missing value in a categorical column of `True` and `False` is written as an empty cell** (hub item B-463). `write_salmon_datapackage()` and `create_sdp()` wrote it to the data file as `TRUE`, without a warning. If you wrote a package from such a column, check its data file. Columns of dtype `bool`, `boolean` and `object` were not affected.

* `datapackage.json` holds a metadata value that is not text as the text that the CSV files hold (hub item B-463). A float `2019.0` in a title was a number there and is now `"2019.0"`. A `Decimal` and most NumPy values, such as an integer from a pandas column, stopped the writer with a `TypeError` and are now written. The metadata CSVs are written as before.

* `set_sdp_column(required=...)` refuses a value other than `True` or `False` (hub item B-463). It wrote `1` or `yes`, which `read_salmon_datapackage()` then read as not required.

* `read_salmon_datapackage()` reads a data file that is empty, or holds only a newline, as a table with no columns (hub item B-463). It stopped with a pandas `EmptyDataError` that named no table. Validation still refuses the package, and the message names the table.

* `create_sdp()` no longer writes a `codes.csv` row for blank text (hub item B-463, the metasalmonpy half of metasalmon's B-48). An empty string in a text column became a code with no value. A text column with only blank cells is now an `attribute`, not `categorical`.

* `read_salmon_datapackage()` reads the creator, the contact's name and email, and the license from `datapackage.json` when the package has no metadata CSVs (hub item B-463). It read only a top-level `creator` and `license`, which the writer does not write. metasalmon already read them.

* **`write_sdp_sssom()` leaves out an optional mapping column that no row fills** (hub item B-453, the metasalmonpy half of metasalmon's B-452, metasalmon pull request #310). The SSSOM/TSV specification says "There SHOULD be no empty columns", but the writer kept one, so the same mappings had different bytes and a different manifest hash when the input carried, say, an empty `predicate_modifier` or `comment` column. The four required columns are always written. Mirrored with metasalmon.

  - **Which bytes change.** Only a mapping set whose input has an optional column in which every cell is empty or missing. A set with no mappings keeps only the required columns, so its bytes change if it had any other. For those sets the `.sssom.tsv` file and its `sha256` in `mapping-sets.json` differ from what 0.6.3 and earlier wrote, and match what metasalmon writes with B-452. Every other set read from a file is written byte for byte as before.
  - **A missing date in a set built in memory is written as an empty cell.** pandas' `NaT` was written as the text `NaT`, which also kept an all-missing date column in the file. Every value pandas counts as missing is now an empty cell, except in `mapping_cardinality`, where a missing value is still refused (hub item B-466). A numeric `NaN` was an empty cell before and still is; metasalmon writes it as the text `NaN` and keeps the column, which hub item B-474 is to change there.
  - **Existing packages.** Nothing rewrites a package on disk. `validate_sdp_sssom()` still accepts one that carries an empty column, and `read_sssom_mapping_set()` still reads the column from it. Writing that set again gives the new bytes and hash, and the column is gone when the new file is read.
  - The vendored SSSOM fixtures keep their bytes, because none of them had an empty column. One set that has three is added, with the bytes metasalmon writes for it.

* **metasalmonpy is licensed under CC BY 4.0 and has a `CITATION.cff`** (hub item B-459). Releases up to 0.6.3 carried no licence file and no licence in `pyproject.toml`. `LICENSE.md` now holds the CC BY 4.0 legal code, identical to metasalmon's, and `pyproject.toml` declares `CC-BY-4.0`, so the sdist and the wheel carry the licence. Building from source now needs setuptools 77 or later, the first that reads that declaration. `CITATION.cff` gives the title, author, abstract, keywords and licence that GitHub's citation box and a Zenodo archive of a release read; it has no version field, so the version stays where it is kept now. Not a behavioural change: metasalmon took the same licence and citation file in its 0.6.3 (metasalmon pull request #298).

* **Three kinds of file that a spreadsheet or a text editor leaves are read as metasalmon reads them** (hub items B-481, B-521 and B-523).

  - **A byte-order mark no longer stops the observation-structure files or the descriptor.** Excel's "CSV UTF-8" puts one before the first column name, so `observation_structures.csv` and `observation_components.csv` were refused for a missing column. `set_sdp_dataset()`, the other setters and `migrate_sdp_methods()` stopped on a `datapackage.json` that starts with one, which `validate_salmon_datapackage()` reads.
  - **A line break at the end of a quoted cell is part of the value.** The reader stripped it, so strict validation passed an IRI that ends in one, and metasalmon refused it. Both now refuse it, and the message shows the break as `\n`. A `value_type` or a `column_role` that ends in a line break, or holds only one, is refused in both modes, as in metasalmon. In every other metadata cell the break now stays in the value.
  - **A byte that is not UTF-8 in an IRI that nobody accepted stops nothing.** In `reviewed_semantic_selections.csv` such a byte in the `iri` of a rejected row stopped the check of the whole ledger, so strict validation passed an invented smn or gcdfo term in an accepted row, with a warning, and `verify_sdp_semantic_iris()` stopped with an error. In an accepted row it still does.

* **`find_terms()` and `suggest_semantics()` say when a term is retired, and rank it last** (hub item B-507). A search for "Integrated status (3-category collapsed)" gave the retired `gcdfo:IntegratedStatusThreeCategory` with nothing to say so. Both now read `owl:deprecated` in smn and gcdfo. A retired term ranks below every current term, and its `definition` begins with `RETIRED TERM:` and gives the term that its vocabulary points to, if it points to one. Its `score` is 100 lower, so it is normally negative. No column is added. `apply_semantic_suggestions()` and `create_sdp()` do not write a retired term into a dictionary that nobody has reviewed. `write_sdp_semantic_closure()` writes the definition that the vocabulary gives, without the notice, so a retired term that has no definition is still reported as incomplete. A term that gcdfo writes as more than one node has the notice on each of its rows. metasalmon makes the same change under B-503.

* **`validate_semantics()` reports the `https` form of a QUDT IRI.** QUDT names its terms with `http`, such as `http://qudt.org/vocab/unit/INDIV`. The `https` address opens the same page but is a different IRI, so a join on it finds nothing. It is a warning, also under `require_iris=True`, and the message gives the IRI to write. The starter dictionary and the examples used the `https` form and are corrected. The scheme and the host are read in any letter case. `write_eml_from_sdp()` still accepts both forms. metasalmon makes the same change (hub items B-507 and B-503).

* A second test now keeps the examples to terms that exist. The test from B-462 reads the full smn and gcdfo addresses in the README, the guides, the code and some of the data files. The new one also reads the short names, such as `gcdfo:SpawnerAbundance`, the other data files and the NuSEDS crosswalks.

* **`validate_semantics()` no longer proposes a parent for a new term** (hub item B-560, the metasalmonpy half of metasalmon's B-559). In `missing_terms`, each measurement column without a `term_iri` had `https://w3id.org/smn/TargetOrLimitRateOrAbundance` as its `suggested_parent_iri`, whatever the column measured, a water temperature included. A parent is a decision about meaning, and the owner of the ontology makes it. `suggested_parent_iri` is now blank in each row. The column keeps its place, and `deduplicate_proposed_terms()` keeps the blank value.

  - **What to do.** If you know the parent of a term, write it into `suggested_parent_iri` yourself. If you do not, leave it blank, and the curator decides. A list of proposed terms that you saved from an earlier result still has that one parent in each row, so clear it there or write the right one. To fill in a list that you saved to a CSV file, read it with `pd.read_csv(path, keep_default_na=False)`: without that argument pandas reads the blank column as numbers, and it refuses an address there.

* A second test now keeps the examples to terms that exist. The test from B-462 reads the full smn and gcdfo addresses in the README, the guides, the code and some of the data files. The new one also reads the short names, such as `gcdfo:SpawnerAbundance`, the other data files and the NuSEDS crosswalks. `data/custom-gpt-prompt.md` no longer names `gcdfo:iadoptMethod`, which is not a term.

* **`find_terms()` gives the whole definition of an `smn` term** (hub item B-509, the metasalmonpy half of metasalmon's B-508). The reader of the `smn` modules split a term at every semicolon, also at one inside a definition, and it ended a text at an escaped quote. So `smn:hasLifeHistory` and `smn:hasJuvenileFreshwaterResidenceDuration` lost the end of their definition, and `smn:hasJuvenileRearingHabitat` lost its quoted words. The search now returns the three in full. No other term and no role hint changes.

* **The small NuSEDS sample no longer calls natural spawners natural-origin fish** (hub item B-531). In `data/column_dictionary.csv`, `NATURAL_SPAWNERS_TOTAL` was described as natural-origin spawners and had the constraint `smn:NaturalOrigin`. NuSEDS counts natural spawners apart from artificial spawners such as hatchery broodstock, so the word says where a fish spawns, and not where it was born. The description says so now, and `constraint_iri` is blank. If you copied this row for your own data, check the same two cells.

## 0.6.3

Joint patch with metasalmon 0.6.3. An SSSOM mapping set may record a reviewed non-match with `predicate_modifier` `Not`. A `Not` row is never read as a match, and any other `predicate_modifier` value is refused. The SDP schema pin and the vendored bundle move to `sdp-0.3.3`, so a package written with a blank `spec_version` declares `sdp-0.3.3`, and every semantic-review `packet_id` changes.

* **SSSOM mapping sets may record a reviewed non-match, and a `Not` row is never read as a match** (hub item B-451, the metasalmonpy half of metasalmon's B-450). The PSC vocabulary build now records a reviewed finding that two terms are not a match with SSSOM's `predicate_modifier` column, value `Not` (psc-salmon-vocabularies `3c8f1c0`). The reader already read, kept and wrote that column; its rules about it change. Mirrored with metasalmon; no deliberate difference.

  - **`predicate_modifier` is empty or exactly `Not`.** `read_sssom_mapping_set()`, `write_sdp_sssom()` and `validate_sdp_sssom()` now refuse any other value, such as `not`, ` Not` or `Yes`, as they already refuse a value outside the enums of `mapping_justification`, `mapping_cardinality` and `predicate_type`. A missing value in memory counts as empty.
  - **A `Not` row is not a positive mapping beside `sssom:NoTermFound`.** "Not a close match to this term" and "no term exists" agree, so a set may carry both for one subject. Before, it was refused as a contradiction. A positive mapping beside a `sssom:NoTermFound` record is still refused.
  - **`Not` on a `sssom:NoTermFound` record is refused**, in `subject_id` or `object_id`, because the SSSOM specification leaves its meaning unspecified. Before, it was read as a gap.
  - **A set that both asserts and negates one subject/predicate/object mapping is refused with a message saying so.** Before, the same set was refused as a "duplicate". A repeated mapping is still a duplicate, and a negated mapping may sit beside a positive one with another predicate.
  - **`verify_sdp_semantic_iris()` skips `Not` rows**, as it skips review-ledger rows that were not accepted: a negated row records a rejected candidate and selects no IRI. An IRI that a positive row also carries is still checked.
  - The canonical writer is unchanged, and a set without the column keeps its bytes. The vendored SSSOM fixtures and their checksums are unchanged.

* **The SDP schema pin and the vendored bundle move to the `sdp-0.3.3`
  release, together and byte for byte** (hub item B-444, the metasalmonpy half
  of metasalmon's B-443, metasalmon pull request #295). `SDP_SPEC_TAG`, and
  with it `DEFAULT_SDP_SCHEMA_BASE_URL`, names the `sdp-0.3.3` tag
  (smn-data-pkg `466d3e8`, tagged 2026-11-24). The eight files the schema
  loader reads are re-vendored from that tag with `git cat-file blob`, and
  `data/sdp-bundle-manifest.json` names the tag and each file's SHA-256, the
  same hashes as metasalmon's manifest. Four of the eight change. In three,
  only the version string changes: the v0.3 profile's `sdp:version`,
  `sdp.rules.yaml`'s `version` and the `spec_version` example in
  `dataset.schema.json`. The fourth, `tables.schema.json`, rewords the
  `method_iri` description to state the ruled vocabulary-graph check: a method
  IRI may reach a resource typed `sosa:Procedure` through zero or more
  `skos:broader` steps. Nothing a validator reads changes. `sdp-0.3.3` is a
  patch release, so the profile keeps its `v0.3` path, and a written
  `datapackage.json` carries the same profile, rules and schema URIs.
  Mirrored with metasalmon; no deliberate difference.

  - **metasalmonpy writes `sdp-0.3.3`.** A package written with a blank
    `spec_version` declares it in `metadata/dataset.csv` and in
    `datapackage.json`, and `migrate_sdp_methods()` stamps it. A package
    written at `sdp-0.3.2` passes
    `validate_salmon_datapackage(require_iris=True)` unchanged. Rewriting one
    prints the patch-release note, not a warning, and a new test holds both.
  - **One hint changes.** `review_metadata()` takes the hint for a bare
    placeholder in `tables.csv`'s `method_iri` from the new description, the
    same text metasalmon prints.
  - **Semantic review packets record `sdp-0.3.3`.** A packet's
    `pins.sdp_profile.version` is the vendored bundle's version, so every
    `packet_id` changes. The conformance fixtures under
    `tests/data/semantic_review/v1/` are copied byte for byte from
    metasalmon's regenerated tree on `main` at `753dbe7`, the merge of pull
    request #295, and `tests/test_semantic_review_parity.py` finds the two
    trees identical.
  - **The R-written round-trip fixture moves by one line.**
    `tests/data/resource_types/r-package/datapackage.json` declares
    `sdp-0.3.3`. metasalmon's own round trip, at #295's head `f65b55d`, whose
    package code `753dbe7` merged unchanged, wrote that change and nothing
    else, and wrote the same bytes on a second pass.

## 0.6.2

Joint patch with metasalmon 0.6.2. The Commons gap reader holds a
`mint_target: profile` gap as `profile-target`.

* The Commons gap reader accepts `mint_target: profile` and holds the row as `profile-target`, so it does not produce a term request or prevent other gaps from being routed.

## 0.6.1

Joint patch with metasalmon 0.6.1. `find_terms()` reports unsupported sources
without hiding supported hits. Measurement names such as `fish_length_in_metres`
now produce the same variable and unit queries in both packages.

* Measurement searches now read headers the way metasalmon does (B-446). `fish_length_in_metres` searches for `fish length` and the unit `meter`. A unit can also come from parentheses, a whole header, or a paired unit column in the same table. If raw unit spellings tie for most frequent, both SDKs choose the first in Unicode codepoint order, regardless of locale. Unit targets can now report `unit_header` or `paired_unit` in `target_query_basis`. A `REVIEW REQUIRED:` description no longer becomes the search text. Inferred spatial extents use R's coordinate spelling, including `60` rather than `60.0` in a longitude review note.

* **`create_sdp()` now reads a unit at the end of a column name, leaves
  administrative dates out of temporal coverage, and flags all-positive
  western longitudes.** Hub queue item **B-441**, the metasalmonpy half of
  metasalmon's **B-440** (metasalmon pull request #285). Mirrored with
  metasalmon; no deliberate difference.

  A measurement column whose name ends in a unit, such as `fish_length_mm`,
  `fish_weight_g` or `depth_m`, now searches for millimeter, gram or meter.
  Before this change, a numeric column whose name mentioned fish was taken
  for a count, so it searched for a count variable and seeded the QUDT
  `COUNT` unit, and `depth_m` got no unit. A column that names a length,
  weight, depth or other physical quantity is no longer searched as a count
  unless its name also says count or number. A one-letter `m` or `g` is read
  as a unit only beside a length or mass word, because `spawners_m` can mean
  males. A compound unit such as `mercury_mg/kg`, `mercury_mg_kg` or
  `eggs_per_kg` is not read, because its last token is only the denominator
  of a ratio. When the search query comes from the label or name rather than
  a description, the unit token is left out of it, so `fish_length_mm`
  searches for `fish length`. The unit IRI is still written as a `REVIEW:`
  draft for you to confirm.

  Dataset temporal coverage now ignores columns that record when a row was
  processed, entered, created, modified, loaded, received or checked
  (`process_date`, `CREATED_DTT`, `DateModified`, `data_entry_date`). Before
  this change, a 2017 processing date set `temporal_end` for a survey that
  ended in 1999. A qualified entry date such as `river_entry_date` still
  counts as an observation. If every date column is administrative, the
  coverage fields stay blank for you to fill in.

  `dataset.csv` now gets a `REVIEW REQUIRED:` note in `spatial_extent` when
  every longitude is positive and the extent lies in the mirror image of the
  North American salmon range (longitude 50 to 180, latitude 30 to 75), where
  a missing minus sign is likely. The note keeps the inferred extent and
  never changes its sign, because the same numbers are correct for data from
  Japan or the Russian Far East. Strict validation refuses the note until you
  replace it with the confirmed extent.

* Unknown `find_terms()` source names now produce `unsupported` diagnostics
  and an incomplete-lookup warning instead of a successful empty search.
  Supported results are retained, supported no-match searches remain successful,
  and mixed unsupported results are not cached. Mirrored with metasalmon.

* Accept the canonical SEMAPV `AgentBasedMatching` justification in SSSOM
  readers and writers. Unknown justifications remain invalid; this does not
  accept or review a mapping. Mirrored with metasalmon.

## 0.6.0

**Released together with metasalmon 0.6.0** (roadmap S16 step 1, joint by
ruling, so no catch-up window opened). Model judgement now runs outside the
package: `write_semantic_review_packet()` writes the shortlists a harness
judges, and `ingest_semantic_assessments()` reads its answers back through the
same validators, against the review-packet contract vendored byte for byte from
metasalmon. The in-package model call (`llm_assess=True`, the eleven `llm_*`
arguments and `chat_decomposition()`) is deprecated and is removed in 0.7.0.
A term search can also be pinned to one smn or gcdfo release, and its result
records the release it read (tern ECOSYSTEM M-12). Where an entry below says an
R change is owed or pending, it describes the state when the entry was written;
`PARITY.md` records what is still open.

* Add bounded, read-only `capture_catalogue_query()` for public KNB/DataONE metadata. Captures preserve raw pages, hashes and provenance, never overwrite evidence, and leave annotations pending. The mirrored R interface is on metasalmon `main` as `capture_catalogue_query()` in `R/catalogue-discovery.R` (metasalmon pull request 227, hub item B-427) [corrected 2026-10-08: this said it was still proposed in a companion pull request]. No publication, model calls or version bump.

  The success receipt is installed atomically. Failure bookkeeping retains raw
  evidence on a best effort basis and re-raises the original error or keyboard
  interrupt, including when a secondary filesystem error or warning occurs.
  Shared offline R/Python fixtures cover complete, capped, empty, unstable,
  duplicate and malformed catalogue pages without a live request.
  Timezone-qualified capture timestamps preserve their original fractional
  precision across supported Python versions, including Python 3.9.

* **Selected semantic-IRI resolution leaves evidence even on failure.**
  `verify_sdp_semantic_iris()` mirrors R B-130/PR244: selected exact HTTP IRIs,
  including validated manifest-bound SSSOM references, are GET checked in
  UTF-8/C order with at most three attempts for transient failures. The default
  GET reads final response headers in a worker with a 30-second deadline,
  including DNS and redirects, closes redirect responses without reading their
  bodies, and kills and reaps an expired worker. The complete
  deterministic five-column CSV is written before an aggregate failure;
  candidate/data URLs and model calls are excluded. HTTP success does not
  establish RDF term presence or semantic suitability. Offline tests prove
  retry/report behavior and compare report bytes with R; they assert no live
  network verification. No release number changes.
  The supported HTTPX/HTTPcore default backend now waits through HTTP103 Early
  Hints for final headers. The optional `[verify]` extra supplies HTTPX>=0.28.1;
  core remains pandas + Requests, including injected verifier requesters. Using
  the default backend without the extra fails clearly before request/report work.
  Its public manual
  redirect flow preserves cookies, origin-bound auth, target-host netrc and
  proxy/CA environment settings without draining bodies or using a private shim.
  Paired localhost proof passes on Python 3.9.6 and 3.13.11. [corrected
  2026-10-08: this said both implementation merges remained outstanding; the R
  half is on metasalmon `main` as `verify_sdp_semantic_iris()` in
  `R/semantic-iri-verification.R` (metasalmon pull request 244, hub item
  B-130), and this half is on `main` here.]

### Breaking changes

* **A package's ownership sentinel is now `.sdp-package`, holding the line
  `sdp-owned`, and `.metasalmonpy-package` is no longer written or
  recognised** (hub queue item **B-127**, the mirror half of metasalmon's
  B-113; ruled by Brett 2026-08-24, hub Q14). `write_salmon_datapackage()`,
  and `create_sdp()` through it, now mark a package directory with one
  sentinel shared with metasalmon rather than a file named after this
  implementation, because what owns the directory is the SDP tooling and not
  one language's copy of it. metasalmon chose the name and content line and
  made the same change in its pull request #197, and both are recorded in
  `PARITY.md` row 51. For a directory you already have:

  - **A package that still has its SDP metadata needs nothing.** The
    `overwrite=True` check recognises it by its metadata CSVs, as it always
    has, and the next write adds `.sdp-package`.
  - **A directory whose only sign of being a package is
    `.metasalmonpy-package` is no longer replaced.** `overwrite=True` now
    raises *"Refusing to overwrite non-metasalmonpy directory"*. If it is a
    package you mean to rewrite, rename that file to `.sdp-package`;
    otherwise write to a new directory.
  - **An existing `.metasalmonpy-package` is left where it is.** A rewrite no
    longer manages it, so it survives unless `prune=True` empties the
    directory. Nothing reads it any more, and you can delete it. The same
    goes for a `.metasalmon-package` that metasalmon 0.5.0 or earlier wrote.
  - **`metasalmonpy.package_io.PACKAGE_SENTINEL` is now `".sdp-package"`.**
    Code that imports the constant to find, create or skip the sentinel
    follows the new name without a change. Code that spells
    `".metasalmonpy-package"` itself no longer finds the file this package
    writes: import the constant instead, or use `".sdp-package"`.

  A package written by one implementation and rewritten by the other now
  carries one sentinel, `.sdp-package`, where it used to collect one from each.

### Added

* **`find_terms()` and `fetch_salmon_ontology()` read a pinned release of smn
  or gcdfo** (tern ECOSYSTEM M-12). `find_terms(release={"smn": "0.0.3"})`
  searches that release instead of the latest ontology. The release is
  downloaded once per process from its version IRI and checked against its
  `MANIFEST.sha256` when it has one; `snapshot_dir={"smn": "<dir>"}` reads a
  local copy of the release directory instead. `attrs["ontology_release"]`
  records what was searched: the version, the declared `owl:versionIRI`, the
  file, its SHA-256 and whether a manifest verified it.
  `fetch_salmon_ontology(release="0.0.3")` returns the release file `accept`
  prefers, cached under `<cache_dir>/releases/`. A pin never falls back to the
  latest ontology: a release that cannot be read, or does not match its
  manifest, raises `OntologyReleaseError`, a new `RuntimeError` subclass. A
  pinned smn release is read from its RDF/XML, and its terms get the role hints
  the module reader gives them, except an entity hint that comes only from
  membership of the `01-entity-systematics` module. metasalmon does the same,
  and the two are held to one set of fixtures, vendored from metasalmon as
  `tests/data/ontology_release/`.

* **Model judgement runs outside the package: `write_semantic_review_packet()`
  writes a review packet for a harness to judge and
  `ingest_semantic_assessments()` reads its assessments back.** Hub queue item
  **B-327**, the metasalmonpy half of **B-326** (metasalmon pull request #194,
  merged 2026-09-26 as `5c99487`), step 1 of stream S16. Brett ruled on
  2026-09-25 (hub Q67) that the model call leaves both packages, and took every
  recommendation in section 10 of the S16 execplan the same day. The seam is a
  file, and it is **one contract shared with metasalmon**: the packet schema
  and the review instructions live in `data/semantic-review/` byte-identically
  with metasalmon's `inst/extdata/semantic-review/`, and metasalmon's
  conformance cases are vendored unchanged under
  `tests/data/semantic_review/v1/`, checked against their `manifest.json`.

  - **The packet** is a deterministic JSON file,
    `review/semantic-review-packet.json`: every slot that still needs a
    decision (for a package path, exactly the queue `review_semantics()` shows,
    re-retrieved at depth `top_n` through `search_fn`, plus the blank slots
    discovery recovers because retrieval found nothing for them at creation;
    for an in-memory dictionary, every target in `semantic_targets`, a target
    with no candidates included), each slot's ranked candidates by index with
    the evidence the validators read (label, IRI, source, ontology, native
    type, role hints, term type, resource kind, type IRIs, definition, scores,
    retrieval query and pass, and every other candidate column under `extra`),
    the measurement bundles with their current slots, the scored excerpts from
    the caller's context documents, the instructions, the decision vocabulary
    and the 30-column assessment schema with an owner and a requiredness per
    column. Its `packet_id` is the SHA-256 of its canonical bytes with
    `packet_id` and `producer` removed. **For every shared case the packet
    written here is byte-identical to metasalmon's, producer aside**, because
    `semantic_review_json.py` renders exactly what metasalmon's hand-written
    emitter renders -- `json.dumps(indent=2, ensure_ascii=False)` with numbers
    by value (a whole number an integer literal, any other through
    `format_number_token()`) -- and every ordering is by code point.
  - **The assessment file** is the frozen 30-column row, one per target,
    bound to the packet it judged by a one-line sidecar `<csv>.packet-id` or
    by `packet_id=`. Each row is validated in the execplan's order: a declared
    error, the decision vocabulary and its alias, a confidence in [0, 1] with
    no clamping, the index cleared on a non-accept before any range check, **an
    accept whose echoed IRI the packet did not offer is an error and never
    applied**, an accept without an index or with one out of range downgraded
    to review, a fractional index refused, an echo naming a different
    candidate an error, an accept carrying a new-term field an error, and a
    retry without a query downgraded. A file-level problem raises
    `SemanticReviewError` with a stable `code` and writes nothing:
    `packet_version`, `packet_integrity`, `packet_unbound`, `packet_mismatch`,
    `header`, `unknown_target`, `duplicate_target`, `provenance`, `no_pass_2`.
  - **A retry is a second harness pass.** A usable `retry_search` query is
    retrieved here under the packet's source policy and depth -- the only
    network the ingester reaches -- and merged with metasalmon's merge; when it
    widens the shortlist a continuation packet
    (`review/semantic-review-packet-pass-2.json`) holds the widened shortlist,
    every slot's pass-1 row and every bundle's pass-1 findings, and nothing
    from that target is merged or escalated until the harness answers it. A
    duplicate query keeps its reason, an identifier-like one records
    `identifier_like_query`, and a rejected shortlist earns no second pass: a
    final `reject_shortlist` escalates at once to `request_new_term`.
  - **The bundle validators run at every ingest**, rebuilt from the packet, so
    accepting the fork-length method for `catch_count` still fails through
    `SEM_METHOD_EVIDENCE_REQUIRED` and accepting `CatchContext` beside
    `CatchAbundance` still raises `SEM_REDUNDANT_CATCH_CONTEXT`.
  - **Persistence is one atomic set** under `review/`: the record
    (`semantic-llm-assessments.csv`), the findings
    (`semantic-validator-findings.csv`), the continuation packet when owed, and
    for a package path the undecided slots' rows of `semantic_suggestions.csv`.
    The metadata CSVs are never touched: applying a choice stays
    `review_semantics()` -> `accept_suggestion()` -> `apply_sdp_semantics()`.
    **No unredacted copy of harness text survives**: every harness-owned
    free-text value goes through `redact_secrets()` at capture, the harness file
    is never copied into `review/`, and one the harness wrote at the packet's
    default location is replaced with its redacted form, with a warning.
  - **`semantic_llm_assessments(path)` reads the persisted record**, typed as
    the 30-column row with the findings in
    `attrs["semantic_validator_findings"]`, where it returned `None` for every
    path before; a symlinked `review/` or record is refused. `prune=True`
    now also warns about an ingested record under `review/`.
  - **Neither function reaches a model provider**, and the network is reached
    only through `search_fn`: `tests/test_semantic_review_packet.py` blocks
    the provider entry points, `requests` and the socket API, and walks the
    package's static call graph from the two functions. That walk found the
    model call reachable through `suggest_semantics()`, which the blank-slot
    recovery first used for discovery; discovery is now
    `semantics._semantic_discover_targets()`, moved out of
    `suggest_semantics()` unchanged, as metasalmon keeps
    `.ms_semantic_discover_targets()`.

* `detect_semantic_term_gaps(commons_gaps="commons-gaps.json")` reads the
  Salmon Knowledge Commons `okf-check.py --gaps` export (hub B-279, mirroring
  metasalmon B-278). The reader keeps every concept record, its lifecycle and
  source order. Request rendering retains held rows for review and sends only
  open, unheld SMN/GCDFO targets to a dry-run preview. No term IRI, definition,
  or type is selected; existing SDP gap behavior and columns remain intact.

### Deprecated

* **`suggest_semantics(llm_assess=True)`, the `llm_*` arguments and
  `chat_decomposition()` are deprecated and removed in 0.7.0** (hub B-327,
  S16 execplan section 6, mirroring metasalmon's B-326). `suggest_semantics()`,
  `infer_dictionary()`, `infer_salmon_datapackage_artifacts()` and
  `create_sdp()` raise one `LLMDeprecationWarning` -- a `FutureWarning`
  subclass, so it is shown by default -- per top-level call when an `llm_*`
  argument holds anything other than its default, after the existing opt-in
  warnings, and `chat_decomposition()` raises one on every call. The opt-in
  contract is untouched: context supplied without `llm_assess` still warns that
  it is ignored and makes no call. Silence it with
  `warnings.filterwarnings("ignore", category=metasalmonpy.LLMDeprecationWarning)`;
  the test suite does, once, in `tests/conftest.py`. The five warnings those
  entry points emit themselves now take `stacklevel=3`, so they are still
  attributed to the caller through the scope that wraps them.

### Internal

* Record the landed, already ruled R date-text code-row seeder convergence
  in parity row 64 and its adjacent registration history (hub B-433, factual
  companion to R B-310/PR232). Runtime and unrelated parity rows are unchanged.

* Document R's explicit Unicode-whitespace supplement in parity row 28 and
  the shared-class comments (hub B-431, companion to R B-137). The effective
  Python memberships and runtime behavior are unchanged.

* **Contributor workflow adopts coherent hub batches** after the canonical
  MetaSalmon policy and this repository adoption both merge. Related eligible
  items held by one owner may share implementation and detailed evidence while
  retaining per-item claims, handoff refs and acceptance. Contributor guidance
  routes common workflow to the canonical `HUB.md` policy.

### Fixed

* **`review_semantics()` shows a model's accept under the candidate it chose,
  and any other decision once per slot and role.** An assessment is one row per
  target, and merging it into the suggestions copies its decision, confidence
  and rationale onto every candidate, with only `llm_selected` saying which
  candidate an accept chose. The console printed `llm: accept` under every
  candidate in the slot, so whoever confirmed a harness's accept of candidate 2
  could not tell which candidate it meant. The accept now stays on the chosen
  candidate, which stays in view past `max_candidates`, and any other decision
  prints once, under `current:`, because it judges the whole shortlist. A
  measurement column's code holds its constraint, entity and method targets in
  one slot, and each target's verdict prints on its own line, naming its role.
  `max_candidates` now caps each of those targets rather than the slot, where
  five candidates for the first target hid every row of the others, and their
  verdicts with them; ranks stay the slot's, as `accept_suggestion()` reads
  them. Suggestions without an `llm_selected` column print as before. And when a
  packet's retrieval finds nothing for a slot, the slot's earlier rows, which
  an import keeps since #110, now carry the assessment just imported rather
  than an earlier one, which could have been an accept. Each is pinned in
  `tests/test_review_console.py` by a test that failed before the change, and
  metasalmon makes the same changes in its pull request 275. The semantic
  review guide gains a section on having your own harness judge the shortlists
  (`write_semantic_review_packet()`, the answer CSV and its sidecar,
  `ingest_semantic_assessments()`), and describes the in-package model call as
  deprecated.

* **`apply_semantic_suggestions(strategy="llm")` applies the candidate the
  harness chose when the selection flag is text.** A package's
  `semantic_suggestions.csv`, and the suggestions an ingest of a package path
  returns, hold `llm_selected` as the text `TRUE` or `FALSE`, and
  `astype(bool)` read `"FALSE"`, a non-empty string, as true. So every
  candidate of an accepted target was selected and the first one applied,
  whichever one the harness chose. The flag is now read as the review console
  reads it. Pinned in `tests/test_semantic_review_packet.py` by a test that
  failed before the change; metasalmon, which refused the text with an error,
  makes the same fix in its pull request 275.

* **The deprecated in-package model call reads a candidate index as metasalmon
  does.** Hub **B-361** fixed two ways metasalmon's assessment validator
  mangled a model's answer and recorded no metasalmonpy half for them, but
  `llm_review._validate_item()` carried both; the 0.6.0 parity audit found
  them. A decision other than `accept` now has its index cleared before the
  range check, so a `reject_shortlist` carrying a stray out-of-range index
  stays a rejection and escalates to `request_new_term`, where it became
  `review` and surfaced no ontology gap. An index that is not a whole number is
  refused rather than truncated: `1.9` selected candidate 1, and now the
  target is recorded as an error row. `2`, `"2"` and `2.0` still select
  candidate 2, and an index that is not a number at all reads as no selection,
  as it does in metasalmon, where it failed the assessment before.
  `tests/test_llm_assessment_validation.py`, the twin of metasalmon's tests for
  these two points, failed before the change. The path leaves in 0.7.0; this
  is a port of ruled behaviour, without a new parity-register difference.

* **NuSEDS crosswalk-filled code terms now appear in `review_semantics()` with
  ranked alternatives when semantic seeding retrieves candidates** (hub queue
  item **B-426**, the mirror of metasalmon's **B-120**). The crosswalk wrote a
  final `term_iri` before discovery ran, so a code it filled got no suggestion
  row, and `include_filled=True` could not recover a shortlist that had never
  been written. `infer_salmon_datapackage_artifacts()` now records which blank
  code IRIs the call itself filled, blanks only the temporary discovery input
  for them, and stamps their candidates with two package-owned columns, on the
  `semantic_suggestions` attribute and in `semantic_suggestions.csv`:
  `prefill_origin` (`nuseds_crosswalk`) and `prefill_iri`. `review_semantics()`
  queues such a slot by default while `codes.csv` still holds the prefill and
  no decision is recorded; `write_semantic_review_packet()` reports the prefill
  as the slot's current value, with candidates from retrieval; and
  `ingest_semantic_assessments()` keeps the provenance when it refreshes the
  shortlist, and leaves a slot's earlier rows in place when the packet's
  retrieval found nothing for it, so the slot does not vanish from the queue
  with its IRI still filled (metasalmon pull request 275 makes the same fix).
  The prefill remains in `codes.csv` until a reviewer changes it; an
  explicit caller IRI remains final, `semantic_code_scope="none"` still
  performs no code discovery, and a manual edit or an applied decision closes
  the slot. The frozen target and assessment rows are unchanged, and no
  ontology term is chosen or changed.

* **Direct opt-in semantic review now keeps enough candidates for the LLM's
  requested shortlist.** Hub **B-302** ports metasalmon's **B-57**: with
  `llm_assess=True`, the first retrieval pass keeps
  `max(max_per_role, llm_top_n)` candidates per role. A request shows at most
  `llm_top_n`, even when `max_per_role` retains more; without LLM assessment,
  retrieval still keeps `max_per_role`. Injected-search tests pin all three
  cases without calling a provider. The new `metasalmonpy[dwc]` optional
  extra declares Frictionless for `dwc_dp_build_descriptor(validate=True)`;
  handling its validation report remains the separate B-300 decision. This
  closes an R-first port, without a new parity-register difference.

* **A missing entry in a source list names no source.** Hub queue item
  **B-421**, which converges metasalmon on this package's reading of a source
  list: each name trimmed with `str.strip()` and lower-cased, an empty name
  dropped and a repeat dropped after its first appearance, in the caller's
  order. One case had no R counterpart to converge on: `None`, NaN and `pd.NA`
  went through `str()` and became the names `"none"`, `"nan"` and `"<na>"`,
  searched as nothing and reported in `find_terms()`'s diagnostics as searches
  that found nothing. metasalmon drops its `NA`, so `find_terms()` and
  `make_source_policy()` now drop a missing entry too, and the two packages read
  a source list identically. `find_terms()`'s docstring now states the whole
  rule, and that `sources=None` searches `sources_for_role(role)`, which it
  always did and metasalmon now does as well (hub B-420, Q70).
  `tests/test_find_terms_sources.py`, the twin of metasalmon's
  `tests/testthat/test-find-terms-sources.R`, failed before the change.
  A review packet's `source_policy.explicit_allowlist` now records that
  normalised list too, as metasalmon's has since its half of B-421 (pull
  request 211); it recorded the list as given, which `PARITY.md` row 65 (g)
  described while metasalmon did the same, and that clause is amended.

* **`fetch_salmon_ontology()` no longer answers a request for one ontology with
  another's body, or one representation's request with another's.** Hub queue
  items **B-334** and **B-336**, the halves of metasalmon's **B-333** and
  **B-335**. Both packages carried each defect in the same shape, so these are
  ports rather than register rows, and the two now apply one rule and one cache
  layout. Each was demonstrated failing before the change
  (`tests/test_ontology_fetch.py`, whose twin is metasalmon's
  `tests/testthat/test-ontology-fetch.R`).

  1. **The default fallback is tried for the default url only.** With
     `fallback_urls=None` a call now tries `https://w3id.org/smn` when `url` is
     the default and nothing otherwise. The fallback used to be tried after any
     url, so a call for smn whose url failed returned gcdfo's body, the old
     default fallback's, with no warning. A list you pass is tried as before,
     and `[]` still names none.
  2. **Each URL and representation has its own cached copy and validators.**
     Every body used to be written to `dfo-salmon.ttl` in `cache_dir`, beside
     one `etag.txt` and one `last_modified.txt`, so fetching smn and then gcdfo
     into one directory left gcdfo at the path the smn call had returned, the
     gcdfo request carried smn's ETag, a Turtle and an RDF/XML fetch of one url
     did the same, and a fallback's ETag sent to the url on the next call could
     bring back the fallback's body as the url's on a 304. A copy is now
     `<key>.ttl`, where `<key>` is the first 16 hexadecimal digits of the
     SHA-256 of the url as requested, a newline and `accept`, and its
     validators are `<key>.etag` and `<key>.last_modified`, which is the layout
     metasalmon writes. A request carries only the validators of the copy that
     URL returned under that `accept`, a 304 returns that copy, and a 200
     replaces the copy's validators rather than keeping any the new answer did
     not send. A copy that is superseded is marked by `<key>.ttl.invalid`
     while it is (the B-423 entry below). **The returned file name changes
     accordingly**; copies cached by earlier versions under the old three
     names are no longer read.
  3. **A 304 with no cached copy is that url's failure**, and the next url is
     tried. It used to write the 304's empty body as the copy and return it.
  4. **A copy holds exactly the bytes the server sent, and is written
     atomically.** It used to be `response.text` written as UTF-8 by opening
     the copy for writing, so a text type sent with no charset was decoded as
     ISO-8859-1 and re-encoded (a UTF-8 e-acute became the four bytes of its
     misreading), and a write that failed part-way left the copy empty. The
     copy is now `response.content`, written through `atomic_io.atomic_write()`
     -- a same-directory temporary and a rename -- as metasalmon writes it with
     `writeBin()` and `file.rename()`, and metasalmon has stopped adding the
     final newline it used to, so both packages store the same bytes. A
     validator file is the header's bytes and a newline, written in binary, as
     metasalmon writes it, where it used to have no newline.

* **`write_sdp_semantic_closure()` reads its `sources` the way `find_terms()`
  does.** Hub queue item **B-421**, extended to the closure writer in both
  packages. It had its own rule, `strip()` and first-wins de-duplication with
  no lower-casing, so `" SMN"` and `"smn"` were two sources here, and
  metasalmon's closure had a different rule again. It now reads the list with
  `_normalize_explicit_sources()`, the rule `find_terms()` and
  `make_source_policy()` apply, and metasalmon's closure uses its twin, so the
  three readers in each package, and the two packages, read a list one way. A
  list with no name left is still refused. `tests/test_semantic_closure.py`
  failed before the change.

* **Defects in the review-packet contract are fixed before it ships.** Hub
  queue item **B-425**, the metasalmonpy half of **B-424**. B-327 found each
  while porting the contract and reproduced metasalmon's behaviour on purpose,
  so that the shared conformance fixtures would agree; Brett ruled on
  2026-09-26 that they be fixed now, in both packages. The vendored fixtures
  under `tests/data/semantic_review/v1/` are metasalmon's regenerated copies,
  byte for byte, and each fix is pinned by a test in
  `tests/test_semantic_review_packet.py` that failed before it.

  1. **The `propose_new_term` alias no longer counts as a downgrade.** The
     ingest summary counts a downgrade when the recorded decision differs from
     the one the harness wrote, and it compared the recorded decision with the
     harness's text lowercased but with the alias unread, so a harness that
     wrote `propose_new_term` was recorded as `request_new_term`, correctly,
     and counted as downgraded. That was metasalmon's count, mirrored: R
     exempted the alias with a named subset that never compared equal. Row
     validation and the count now read the decision through one helper
     (`semantic_review_ingest._read_decision()`), and the `row_errors` case
     records four downgrades where it recorded five.
  2. **Every role of a code value of a measurement column reaches the packet
     as its own target.** Discovery gives such a code a constraint, an entity
     and a method target, and all three write into the code's one `codes.csv`
     `term_iri`, so they share one slot id. A target unit was keyed by its slot
     alone, so the three collided: an in-memory `write_semantic_review_packet()`
     raised *"units must have unique keys"*, and a package path kept only the
     first role's shortlist, because it took one queued target per slot. A
     target unit's key is now its slot and its role,
     `target:<slot_id>|<dictionary_role>` (`semantic_review_packet._target_address()`,
     metasalmon's `.ms_semantic_review_target_address()`), so every packet
     holding a target unit has new bytes and a new `packet_id`; bundle keys are
     unchanged, and `packet_version` stays `semantic-review-packet/1.0`
     because the contract has not been released and nothing reads a target
     key back. On a package path the queue now gives one target per slot and
     role, and blank-slot recovery asks whether each target, not each slot, has
     a suggestion row, so a role that found nothing at creation is recovered
     even when another role of its slot has rows; a slot with a recorded
     decision still recovers nothing. The ingester's rewrite of
     `semantic_suggestions.csv` replaces rows target by target, so finalizing
     one role no longer drops another role's rows, whether that role is still
     awaiting its second pass or was accepted a pass earlier. The vendored
     schema's `unit_key` description says what a target key holds, and the new
     shared case `code_roles` pins the in-memory build.
  3. **`prune=True` warns before it deletes a review record in a package with
     no shortlist file.** `package_io._warn_pruning_recorded_decisions()`
     returned early when there was no `semantic_suggestions.csv`, before it
     asked whether `review/` held an ingested record, as metasalmon's did. A
     packet that holds only blank slots with no candidates leaves exactly that
     package: ingesting `review` or `request_new_term` answers for it writes
     `review/semantic-llm-assessments.csv` and no shortlist file, so a later
     rewrite with `prune=True` deleted the whole record without a word (raised
     in the Codex review of pull request #72). The record is now looked for
     first, whatever the shortlist file's state.
  4. **Two assessment records concatenate** (this package only). A record from
     `ingest_semantic_assessments()` or `semantic_llm_assessments(path)`
     carried its validator findings as a DataFrame in
     `attrs["semantic_validator_findings"]`, and `pd.concat()` compares its
     inputs' `attrs` whenever every input has some: a DataFrame has no truth
     value, so concatenating two records, from two sessions or two packages,
     raised `ValueError` -- the hazard B-370 removed from the retriever. The
     findings now ride there column by column, as
     `DataFrame.to_dict("list")` renders them
     (`semantic_review_ingest.findings_attr()`), so records concatenate, and
     keep the findings when theirs are equal; `pd.DataFrame()` of the attribute
     is the findings frame, with its nine columns even when there are none, and
     the ingest result's `findings` member is the frame itself. metasalmon
     attaches the findings tibble as an attribute, where nothing compares it,
     and `PARITY.md` row 65 records the difference. The deprecated
     `suggest_semantics(llm_assess=True)` still attaches a frame, and goes with
     it in 0.7.0.

* **A retry query written as a CURIE is recognised as an identifier whatever
  letters it holds.** Hub queue item **B-381**, the mirror of metasalmon's
  **B-380**. B-362 ported metasalmon's retry-query classifier with the quirk
  in its identifier pattern reproduced on purpose: R ended the CURIE in
  `[^\\s]+`, which its default regular-expression engine reads as "neither a
  backslash nor the letter s", so `smn:species` and `smn:MeshSize` were
  lexical queries and `abc:d e` was an identifier, in both packages. metasalmon
  now ends it in `[^[:space:]]+`, and the port follows in the same shape: the
  local part negates R's whitespace class as `llm_review.py` already writes it
  out for the normalizer, not Python's `\S`, which would also refuse the
  no-break spaces, NEL and U+001C-U+001F that R keeps in a CURIE. Both callers
  change: the assessment ingester records such a query as
  `identifier_like_query` and does not issue it (the `retry_dead_ends` case now
  makes one search call where it made two), and the deprecated in-package
  retry asks the model for a plain-language replacement query, as it always
  has for an identifier-like one, instead of searching the CURIE.
  `tests/data/llm_review/r-retry-query-verdicts.json` is regenerated by running
  R at metasalmon `0af9ddd`, the B-380 commit, over a corpus that gains five
  cases (among them `abc:s`, B-380's own case, and a no-break space inside a
  CURIE, which pins the class against `\S`); the three cases that pinned the
  quirk flip, and nothing else in the file moves.

* Installation instructions now use the released `v0.5.0` source archive,
  rather than `main`, and explain the difference between a release parity claim
  and unreleased changes. The obsolete claim that no tag packages
  `metasalmonpy` is removed (hub backlog #110).
* **Implicit empty HTML bodies no longer expose head titles as context.**
  Hub B-435 records body-element scope even when body or optional head-end
  tags are omitted and the elements contain no visible text. Such files are
  skipped with the existing empty-context warning; genuine head-only and
  frameset/frame no-body fallback, hidden script/style exclusion, text
  decoding and chunking remain unchanged.

* **HTML context excerpts now follow metasalmon's body selection.** Hub
  **B-386** excludes head, script and style text when a body exists, while
  keeping Python's `html.parser`. A document with no body retains metasalmon's
  whole-document fallback, so a head-only title can still be context text;
  script and style never are. The existing decoder, chunking, source labels
  and remaining library-specific extraction scope stay unchanged.

* `verify_sdp_semantic_iris()` preserves legal semicolons in the eleven scalar
  fields explicitly declared by the canonical metadata schemas (B-130). The
  dictionary constraint list and SSSOM pipe lists keep their existing
  separators; unknown extension fields keep their existing representation.
  The verifier previously could report success after checking a truncated
  scalar prefix. No identifier, report column or retry policy is changed.
  The same exactness now covers five scalar slots in the three extension
  files already collected: observation component relations, decomposition
  concepts/components, and the retained legacy procedure/protocol registry.
  A bound decomposition concept was already checked through its dictionary
  term; its illicit extra prefix request is now removed as well. The legacy
  registry is not reinstated in the current SDP profile.
  An explicit supported `semantic_review.path` in the reviewed EML sidecar
  now selects only that ledger, avoiding false failures from unused legacy
  selections. Absent, unqualified or ordinarily malformed sidecars retain
  the existing two-ledger fallback; Q62 tag refusal and selected-resource
  containment remain native gates. No new hash or target validation is added.

* Selected semantic-IRI verification removes credentials embedded in an
  external final URL before returning results or writing the deterministic
  report. Exact selected identifiers and other URL components are preserved.

* **Every semantic review marker consumer uses Q63's ASCII spelling.** B-345,
  paired with R's B-344: optional ASCII spaces/tabs, `REVIEW` in any ASCII
  case, optional spaces/tabs and a colon. Stripping removes one marker and
  spaces/tabs after the colon, preserving the suffix. Review decisions,
  package prefills, dictionary/package validation, method migration,
  deterministic bundle validation and decoded IRI-bearing EML/OAI-ORE fields
  share that definition. Document guards retain their existing case-sensitive
  literal `REVIEW:` serialized check. Titles, abstracts and labels beginning
  `Review:`, ordinary identifiers, and `Peer review:`/`preview:` narrative
  remain accepted. Dotless-i, Unicode space and line breaks before the marker
  or colon are excluded; malformed parsed IRIs retain the strict shape check.
  Newly swept dataset/code IRI fields retain that same strict shape owner,
  with existing placement exclusions; default validation stays unchanged.
  The existing CSV reader's trim approximation remains a boundary: a quoted
  leading LF in an accepted suffix is preserved on write but trimmed on read.

* **Strict REVIEW marker checks cover all four metadata files** (hub B-230,
  mirroring landed metasalmon B-177). Dataset and codes markers now join table
  and dictionary findings in strict refusal and default semantic warnings.
  The EDH collector includes dataset markers, and the metadata scan retires
  its interim file allowlist while keeping schema-declared fields and the
  dictionary validator's fixed six IRI fields. Marker spelling, placement and
  malformed-IRI checks remain unchanged.

* **Multiline context uses its first token for phrase anchors** (hub B-385,
  porting metasalmon B-384). An underscore or hyphen on a later line no longer
  rejects an otherwise anchored procedure chunk. Identifier-like leading
  tokens, mismatched phrases and exact identifier anchors keep their existing
  checks. The shared evidence pin is regenerated from landed R source.

* **Optional writer fields follow the selected schema (hub B-252).** A direct
  `write_salmon_datapackage()` call no longer adds bundled optional fields absent
  from both the caller's dataset, table or codes frame and the selected schema.
  Table inference also aligns its minimal frame to that schema. Existing caller
  extras remain, including fields inference deliberately supplies. Dictionary
  validation still adds its optional semantic fields, as R does; public reader
  normalization is unchanged. Paired R/Python probes corrected the original
  `create_sdp()` premise, and default output bytes match the pre-fix baseline.

* **SSSOM optional fields use their schema ranges** (hub B-270, mirroring
  metasalmon B-269). `subject_category`, `object_category` and
  `similarity_measure` accept text without a CURIE prefix declaration.
  `predicate_type` uses the predicate-legal SSSOM entity-type enum in rows and
  propagated metadata; invalid values and the two schema-forbidden predicate
  types are refused. Genuine reference, package-profile and byte contracts
  stay intact, and packages round-trip all four fields.

* **Semantic closure refuses undefined YAML tag handles** (hub B-429, the
  separately tracked Q62 port after B-341). An undeclared handle such as
  `!e!foo` now reports `eml-mapping.yml` before either closure output is written
  or its sidecar bytes change. Known core tags, bare `!` and quoted lookalikes
  remain accepted; unrelated malformed and non-mapping YAML retain their
  existing default-path fallback.

* **NuSEDS AREA is labelled as a sub-district (hub B-402).** The sample
  column dictionary now describes AREA as a DFO sub-district code, matching
  metasalmon's B-401 correction. Its identifiers and semantic IRI fields stay
  unchanged.

* **Semantic closure reports actual code-row addresses (hub B-266).** A
  code-resolved procedure's gap or incomplete-evidence report names every
  carrying `codes.csv term_iri` row, with its dataset/table/column/code keys,
  rather than a nonexistent `method_iri` field. Shared IRIs retain separate
  addresses and request drafts. Warnings distinguish unique IRIs from package
  addresses, and code ordering follows the R B-265 port.

* **Configuration inventory (hub B-59 companion).** Add a guide to the current
  Python schema overrides, retrieval switches and provider/credential fallbacks,
  with their precedence and the planned in-package provider removal in 0.7.0.
  It documents actual Python names and existing private warning/UUID state;
  no API or runtime behavior changes.

* **Semantic closure refuses unknown YAML tags in its EML sidecar.** Hub
  **B-341**, the Python half of Brett's Q62 ruling, reports the sidecar file
  when `!expr` or another tag PyYAML cannot construct appears, before writing
  either closure file or changing the sidecar. Untagged declared paths remain
  authoritative; the reader's existing fallback for malformed or non-mapping
  YAML is unchanged. Metasalmon's corresponding closure reader is B-340, and
  no new parity-deviation row is introduced.

* **Strict validation refuses malformed semantic and table IRIs.** B-343,
  paired with R's B-342 and the Q63 ruling: the six dictionary semantic IRI
  fields and every `*_iri` field in `tables.csv` require the existing absolute
  IRI shape under `require_iris=True`, including undeclared table extensions.
  A shared shape helper uses R's enumerated whitespace class. Blanks keep
  their existing checks, recognized REVIEW markers are reported once, and
  method/protocol placements keep their existing unconditional checks.
  Existing semicolon-separated `constraint_iri` lists are checked component
  by component; empty components remain malformed and a REVIEW marker in
  any component is reported once for that dictionary row.
  Direct dictionary whitespace is present and malformed; missing values and
  exact empty strings retain their checks. CSV checks consume parsed values
  after the reader's existing ASCII trim. Non-strict validation and the separately tracked dataset/codes/extra
  dictionary scan gaps are unchanged. No term IRI or grammar is selected.

* **Date columns keep their temporal role without a date-like name.** B-349,
  porting Brett's 2026-09-25 ruling: all present date/datetime objects or text
  accepted by B-188's readr guess infer `temporal`; value typing shares that
  guess and distinguishes `date` from `datetime`. The bundled NuSEDS
  `START_DTT` and `END_DTT` columns read by pandas now infer `date` instead
  of `string`. Identifier and identifier-qualifier precedence, explicit
  categorical intent, empty/mixed non-date columns and ordinary code lists
  retain their existing roles. R is unchanged; no new parity-deviation row.

* **EML temporal coverage accepts the SDP UTC-instant spelling.** B-355,
  mirroring B-354 and Brett's 2026-09-25 ruling: each
  `YYYY-MM-DDThh:mm:ssZ` endpoint is split into `calendarDate` and `time`.
  Joining the two fields with `T` restores the persisted value exactly,
  including `Z`. Years and dates remain a single `calendarDate`, mixed
  endpoints work independently, and off-profile text remains intact for
  validation. The public writer's EML 2.2.0 schema check stays in force.

* **Vocabulary-backed columns keep their values when applying a dictionary.**
  Hub **B-347**, paired with metasalmon **B-346**, implements Brett's
  2026-09-25 ruling: if any codes row for the same table and column names a
  vocabulary and has no code value, that column skips the code list and its
  unlisted-value warning. Missing, blank and omitted `code_value` all qualify.
  A vocabulary-only row beside enumerated codes still backs the whole column;
  declared type and categorical-role behavior remain in force. Ordinary code
  lists continue to apply labels and report unlisted values. This is a ruled
  repair in both packages, with no new parity-deviation row.

* **SSSOM metadata refuses explicit YAML tags.** Hub **B-353**, the Python
  half of **B-352**, implements Brett's 2026-09-25 Q62 ruling. Local tags such
  as `!expr`/`!foo`, `!!` tags and verbatim tags now fail with the existing
  not-valid-YAML error naming the file, including anchored, nested and flow
  values and compact block-list mappings/sequences. Quoted exclamations and
  ordinary plain text remain text; tag-like text in a trailing YAML comment
  is ignored, while quoted hashes and IRI fragments remain content. Package
  validation still proves the mapping file was read and no expression was
  evaluated; it now refuses the tagged package. No dependency, public
  signature, canonical writer bytes or parity-register row changed.

* **Whole-number float years keep their temporal role when a CSV cell is
  blank.** Hub **B-348**, porting Brett's 2026-09-25 ruling: the year-shape
  predicate reads numeric `2001.0` as `2001`, matching R's `as.character()`.
  The `BY` column from `BY,n / 2001,1 / ,2 / 2003,3` now types `temporal`
  through `infer_column_role()`. Fractional values such as `1850.5` and text
  such as `"1850.0"` remain non-year-shaped; float spawner counts retain their
  measurement role. Other character rendering and R's implementation are
  unchanged. This is a ruled port, with no new parity-deviation row.

* **A persisted assessment reads back as written, and a retry query gets the
  verdict metasalmon gives it.** Hub queue item **B-362**, the metasalmonpy
  half of the S16 convergence that precedes the shared review-packet contract
  (S16 execplan, section 3.4 and decisions 11 and 12, ruled by Brett on
  2026-09-25). Two defects, each shown failing before the change.

  1. **`normalize_assessment_rows()` reads the strings `TRUE` and `FALSE` as
     the booleans they name.** The `llm_exploration_used` column went through
     `.astype(bool)`, so the non-empty string `"FALSE"` -- what a persisted
     assessment CSV carries once every column is read as text -- became
     `True`. Measured on `main` `ba1b54a`: one row with `"FALSE"` normalized to
     `[True]`. A cell is now cast as metasalmon's
     `.ms_llm_cast_assessment_column()` casts it: a boolean stays itself,
     `true`/`t`/`1` and `false`/`f`/`0` (any case, trimmed) name the two
     values, a missing cell keeps the column's standing default of `False`,
     and text that names no boolean raises `ValueError` rather than being read
     by truthiness -- so `"yes"`, which used to normalize to `True`, is
     refused.

  2. **The retry-query classifier is a port of metasalmon's**
     (`.ms_llm_normalize_query_text()`, `.ms_llm_query_looks_like_identifier()`
     and `.ms_llm_classify_retry_query()`), returning the same four members
     (`query`, `original_query`, `disposition`, `rejection_reason`) with R's
     disposition vocabulary. Three verdicts change. **(a)** The identifier
     pattern is R's, so a CURIE whose prefix carries an underscore or a digit
     -- `gcdfo_v2:X` -- is identifier-like and takes the plain-language
     fallback instead of being searched as a lexical query; the old pattern
     (`[A-Za-z]+:`) missed it. **(b)** The duplicate check folds case over
     ASCII letters only, the same in every locale, where it used `casefold()`:
     `STRAßE` is no longer a duplicate of `strasse`, and a pair differing only
     in a non-ASCII letter's case (`ÉTUDE` / `étude`) is not a duplicate
     either. That is the ruled target rather than what current R does -- R's
     `tolower()` folds non-ASCII letters by locale -- and metasalmon moves to
     it under **B-361** point (5), which is the metasalmon half of this item.
     **(c)** The query that is retried and recorded in
     `llm_exploration_queries` is the whitespace-collapsed one, as R records
     it; the raw string was used before. The whitespace class is R's `\s` as
     measured under a UTF-8 locale, written out because Python's `\s` also
     swallows no-break spaces.

* **The bundle validators give metasalmon's verdicts on the same input.** Hub
  queue item **B-360**, ruled 2026-09-25 when Brett took every recommendation
  in section 10 of the S16 execplan (decision 9): the two packages converge on
  R's validators, this package moving, because they are the richer and more
  recently hardened set and the shared review-packet fixtures (B-326 / B-327)
  fail until the two sides agree. `llm_review.py`'s validator block now mirrors
  `R/semantic-bundle-validators.R` function for function. What moved: the
  **dimension classifier** gains area, volume, flow and speed with R's rules —
  a value that is a whole compound unit (`m3/s`, `km/h`) decides on its own, a
  time denominator counted twice or raised to a power means a derived quantity
  the classifier does not name, one denominator adds `rate`, and a strong
  physical dimension wins only alone and only without a rate (this package had
  five classes, treated any denominator as rate-or-nothing, and matched the
  compound units as substrings); the **field anchors** are R's — the column
  names are the candidates and the labels stand in only when there is no
  column name, a candidate needs two tokens of three or more characters, or six
  characters that are not a weak singleton, and a chunk meets a phrase anchor
  only when it starts with the phrase after leading markup and its leading
  token carries no `_` or `-` (this package anchored on names and labels
  together and counted every whitespace-separated token); the
  **method-evidence** predicate gains R's two `by … <observer|technician|…>`
  and `by … <model|algorithm|estimator|…>` alternatives and spells `caliper` as
  R does; **role hints split on `|` only**, keep their order and case, and a
  comma-joined hint is one hint (this package split on `|`, `,` and `;`,
  lowercased and sorted); the **paired-redundancy rule** reads the slot IRIs
  the dictionary already holds, so a `CatchAbundance` the dictionary carries
  pairs with a newly accepted `CatchContext` (this package read only the
  accepted candidates); evidence text drops missing values instead of
  rendering them as empty pieces; findings come in R's order (method,
  constraint, modifier, role type, dimension, pair, redundancy); and every
  regex R runs with `perl = TRUE` runs ASCII-only here too, as PCRE does in R.

* **`datapackage.json` and `metadata/dataset.csv` spell a typed instant the
  same way, in the form Brett ruled.** A `datetime`/`Timestamp` in
  `temporal_start` or `temporal_end` reached both files through two different
  renderers and they disagreed about everything. Measured before the fix,
  2026-09-16 on pandas 3.0.5 / Python 3.11.15, for
  `datetime(999, 6, 5, 13, 45, 30)` and `datetime(2024, 12, 31, 0, 0, 0)`:

  ```
  descriptor start : 0999-06-05T13:45:30    csv start : 999-06-05 13:45:30
  descriptor end   : 2024-12-31T00:00:00    csv end   : 2024-12-31
  ```

  All four cells differed — separator, zone marker, year padding, **and**
  whether an all-midnight column keeps its time at all. Both files now read
  `0999-06-05T13:45:30Z` and `2024-12-31T00:00:00Z`.

  The spelling is **ruled, not chosen**: Brett ruled it on **2026-09-14**, once
  for both implementations so that neither side's implementer picks one —
  readr's ISO instant form, the `T` separator and the `Z` zone marker.
  metasalmon adopted it the same day (hub **B-115**, metasalmon pull request
  #118); this is the mirror half, hub queue item **B-145**. It opens no new
  `PARITY.md` row — row **56** already owns this divergence and named this very
  ruling as its retirement condition, so it is amended in place.

  **Two thirds of the defect were pandas', not this package's, and that is why
  the CSV side had to move too.** A column of `datetime.datetime` becomes
  `datetime64[us]`, and `to_csv` renders it **column-wise**: the year is
  unpadded below 1000, the separator is a space, and the time is dropped
  entirely when every value in the column is midnight. One cell's bytes
  depending on the other rows in its column is exactly the shape `AGENTS.md`'s
  *one value, one rendering* contract names. `str()` of the same value and an
  object-dtype column pad and keep the time, so the module converged on the
  padded form everywhere it rendered text itself and nowhere pandas rendered
  for it.

  **`resource_types.iso_instant_text()` is now the single renderer**, and that
  is the substance rather than a tidy-up. The string `_iso_seconds(x) + "Z"`
  stood at **four** call sites across two modules — `render_resource_frame()`
  twice, `observation_structures._typed_character()` and
  `._normalize_typed_values()` — and **two of them wrote a different string
  from the other two for the same tz-aware instant**. Measured on the pre-fix
  tree for `datetime(2024, 12, 31, tzinfo=UTC-08:00)`: `render_resource_frame()`
  gave `2024-12-31T00:00:00Z`, a local wall clock wearing a `Z`, where
  `_typed_character()` gave the correct `2024-12-31T08:00:00Z` — which is also
  what `readr::write_csv()` writes for the same value (measured, R 4.3.3 /
  readr 2.2.0). Every suite stayed green throughout, because each test built
  its expectation with the same call it was testing. All four now call one
  function, which folds to UTC and pads the year by construction, so the
  tz-aware case **converges onto metasalmon** rather than merely becoming
  self-consistent. `tests/test_platform_determinism_guard.py` gains a call-site
  guard that fails on a fifth, in the shape of the `strftime` guard beside it.

  **A second, smaller defect was found by wiring the renderer up and is fixed
  here rather than deferred.** `pd.NaT` **subclasses** `datetime.datetime`, so
  `render_resource_frame()`'s object-column branch accepted a missing value and
  raised `ValueError: cannot convert float NaN to integer` — while its own
  `datetime64` branch two lines above guarded with `pd.isna`. One function, two
  branches, two answers. Measured on clean `main`: an object column holding one
  instant and one `NaT` raised; the `datetime64` column rendered
  `['2024-12-31T00:00:00Z', None]`. `readr::write_csv()` with metasalmon's own
  NA token writes a missing `POSIXct` as the **empty field** rather than
  aborting, so raising was a divergence from metasalmon too. `is_instant()` is
  now the shared test — `value is not pd.NaT` rather than `pd.isna`, because an
  object column may hold a list or an array whose `pd.isna` returns an array. It
  is fixed rather than filed because the crashing branch is a line this change
  already rewrites, and leaving one caller of the new single renderer crashing
  on a missing value while the other did not would re-create in miniature the
  inconsistency this entry is about.

  **One residual is deliberately left open and measured rather than decided.**
  Each implementation now agrees with itself; below year 1000 they do not agree
  with each other. Measured 2026-09-16 on one Linux container (R 4.3.3 / readr
  2.2.0, pandas 3.0.5), driving each writer over the same fixture: metasalmon
  writes `999-06-05T13:45:30Z`, this package writes `0999-06-05T13:45:30Z`, and
  for `2024-12-31T00:00:00Z` the two agree exactly. On macOS R 4.5.2 metasalmon
  wrote the padded form and would agree (cited from B-115, not re-measured
  here). Which year is correct is hub item **B-161** and is Brett's, because
  padding R's CSV side means reopening backlog #93 item 1 deliberately. Reached
  only from a caller-supplied typed instant, which neither implementation
  produces on its own.

* **`validate_salmon_datapackage()` now checks three things it had been
  claiming and not doing.** Ported from metasalmon pull request #111 (backlog
  **#49**), hub queue item **B-124**. This is R-shipped-first lag being closed,
  not a deliberate difference, so it opens no `PARITY.md` row.

  1. **A column the dictionary declares `required` must not ship missing
     values.** The flag was inferred, written to `column_dictionary.csv`,
     parsed back to boolean, exported as Frictionless `constraints.required`
     and read by nothing that compared it to the data — so a package could
     state a column is required and ship blanks in it. Only columns present in
     the data are checked; an absent one was already reported.
  2. **A schema-required metadata field must not be blank.** The Frictionless
     schemas have carried `constraints.required` since the schema bundle
     landed, `review_metadata()` reports a blank one as blocking strict
     validation, and strict validation let it through — the placeholder scan
     only sees a field that *says* it is missing, not one that is. A blank
     **key** field is structural in every mode, because a row without its key
     cannot be addressed; a blank **non-key** required field takes the
     placeholder channel, warning by default and erroring under
     `require_iris=True`, so a freshly created package stays valid until the
     user asks for the strict answer. A column the file does not have counts as
     blank in every row, in all four metadata files.
  3. **A corrupt SSSOM mapping set or measurement decomposition is refused.**
     Both artifacts have had their own validator since they shipped and only
     the KNB publication and archive paths called them, so end-to-end
     validation reported success over a manifest whose SHA-256 no longer
     matched its bytes. Presence is detected by the managed file names and
     never by scanning `metadata/semantic/`, so an editor backup or an
     unapproved draft there stays local and unread.

* **`migrate_sdp_methods()`'s nothing-to-migrate report carries the same three
  columns as every other exit.** Its early return built
  `pd.DataFrame(columns=["table_id", "method_iri"])`, so
  `report["tables"]["columns"]` raised `KeyError` in exactly the case where the
  package was already clean — the branch least likely to be exercised — while
  the populated build and the no-placement return both named all three.
  Brett ruled the three-column shape on **2026-09-14, for both
  implementations**; hub queue item **B-144**, the mirror half of metasalmon
  backlog **#112** (hub **B-112**, metasalmon pull request #117).

  R was the side that moved: this restores the frame this package had
  before S10 chunk A, and `PARITY.md` row 9 is amended in place.

* **The test suite runs from a checkout at any path.** The repository root is
  the package, and pytest named it after the directory the checkout sits in, so
  the suite only worked when that directory was called `metasalmonpy`. Hub
  queue item **B-191**. `tests/conftest.py` now binds `metasalmonpy` to the
  checkout it lives in, `tests/__init__.py` is gone, and
  `tests/test_import_route_guard.py` runs a copy of the checkout under two
  directory names. Nothing the package does changes.

* **The documented `pip install -e ".[test]" && pytest -q` runs the whole
  suite.** Hub queue item **B-227**. `tests/test_validation.py` and
  `tests/test_term_deduplication.py` imported package modules by top-level
  name, which bare `pytest` cannot resolve, so it stopped at two collection
  errors; they now import through `metasalmonpy`, and a `bare-pytest` job in
  `.github/workflows/parity.yml` runs the documented command on every pull
  request.

* **A measurement column whose values all look like years is no longer typed
  `temporal`.** Ported from metasalmon pull request #152 (backlog **#53**),
  hub queue item **B-240**, the mirror half of **B-53**. This is
  R-shipped-first lag being closed, not a deliberate difference, so it opens
  no `PARITY.md` row.

  `infer_column_role()` typed a column `temporal` whenever every value was a
  four-digit number from 1800 to 2500, reading the values alone and ahead of
  any measurement word in its name. So a small stock's `NATURAL_ADULT_SPAWNERS`
  of 1850, 2003 and 1999 became a `temporal` column. `suggest_semantics()`
  skips temporal columns, so the column left the whole semantic pipeline with
  no variable, property, entity or unit target and no warning, while the same
  column holding numbers outside that range was typed `measurement`.

  The year shape now decides unless the name's words include a measurement
  word (one the measurement check already reads: `count`, `total`, `spawners`,
  `escapement`, `weight`, `depth` and the rest) or a sample or partition size,
  and no date or time word. Then the year shape is not consulted, and the
  column is typed by the checks that follow exactly as it would be with values
  outside the year range. Words are split at whitespace, punctuation and case
  changes, so `Water depth(mm)` and `adult/count` are measurement names, while
  the year word in `Escapement (yr)` and `count/year`, or a plural one as in
  `escapement_years`, keeps them `temporal`, as `count_year` always was. Whole
  words rather than the broader measurement hint, because that hint's
  substring and unit patterns match names that are not measurements: `temp`
  inside `temporal_start`, and any parenthetical containing a `g`, such as
  `Cohort (Aug)`.

  **Not covered, as in R:** a name whose only measurement evidence is a
  substring (`ADULTCOUNT`) or a unit in parentheses (`Mass (kg)`) is still
  `temporal` when its values look like years. The words decide only whether the
  year shape may decide, and the role checks after it read the name as before,
  so a year-shaped `adult/spawners` or `fish/weight` is no longer `temporal` but
  not `measurement` either: it gets the role it gets with any other values.
  **Nor does it touch a `float64` column,** which never looks year-shaped here:
  the values are rendered through `str()`, and `str(1850.0)` is `"1850.0"`. R
  reads a double column of the same numbers as year-shaped. So a year column
  that pandas reads as `float64`, as it reads any integer column with a missing
  cell, is typed from its name alone here: `pd.read_csv()` on
  `BY` / `2001` / (blank) / `2003` gives an `attribute`, where
  `readr::read_csv()` on the same text gives R a `temporal` column. That was
  true before this change and still is.

* **The call `review_semantics()` prints for a measurement column's own slot
  now runs when the column has a code list.** Hub queue item **B-242**, the
  mirror half of metasalmon's **B-151** (metasalmon pull request #153). A
  measurement column's `entity_iri` and `constraint_iri` targets share their
  roles with the `codes.csv` targets of its codes, and an omitted `code_value`
  matches every code. So the column's own slot printed
  `accept_suggestion(review, "spawner_count", "entity", rank=1, table="spawners")`,
  which matched that slot and every code's slot and raised *"That column and
  role match more than one review slot"*; its `reject_suggestion()` line did
  the same. The refusal's list of arguments to add was no way out either,
  because the option it offered for the column's slot was the `table=` the call
  already carried. Measured through `create_sdp(semantic_code_scope="all")`
  with two codes on a count column, on `e595752`: 6 of the 33 printed calls
  raised.

  `review_semantics()` now prints `code_value=""` whenever `table` alone would
  not select the column's own slot, and the refusal offers it too. A blank
  `code_value` (`""`, `pd.NA` or `NaN`) selects the slots that belong to no
  code, while `None`, the default, still leaves it unconstrained, as R's
  `NULL` does. The matcher already read a blank that way, where metasalmon's
  raised, but it also matched a code slot whose `codes.csv` row leaves
  `code_value` empty because it supplies `vocabulary_iri`, which the codes
  schema allows.
  Whether a slot is a code's is now read from its file, so a blank never
  selects a code's slot. An omitted `code_value` still matches every code, and
  no earlier version printed a blank one, so every call an earlier version
  printed resolves as it did.

  One case is not fixed, in either implementation. A code slot whose
  `codes.csv` row has no code value has no call of its own that tells it apart
  from another slot of the same column, role and table, such as the column's
  own slot. Its printed call still refuses as ambiguous, as it did before, and
  never decides the other slot.

* **`apply_salmon_dictionary()` names each code value it turns into a missing
  value.** Hub queue item **B-241**, the mirror half of metasalmon backlog
  **#55** (hub **B-55**, metasalmon pull request #154). A value that is present
  in a column and absent from the column's code list has no category, so it
  becomes missing, and until now it did that without a word. Under pandas 3 the
  only signal was pandas' own `Pandas4Warning` that building a Categorical from
  such a value "will raise in a future version". Under pandas 2.2 there was no
  signal at all. Each such value is now named in one `RuntimeWarning` per
  column, under either value of `strict`, because `strict` governs type
  coercion. Missing and blank values are not named. Past twenty values the list
  is shortened the way cli shortens R's (the first eighteen, an ellipsis, and
  the last two), and the count is always given in full.

  The value is blanked explicitly, before the Categorical is built, so the codes
  step no longer relies on the construction pandas deprecates. That includes a
  column that is already a Categorical, whose unused categories are dropped
  first. One consequence goes beyond the report. A code list pandas cannot
  build a Categorical from, because a `code_value` repeats or a hand-built one
  is missing, used to send the column to the fallback that keeps it as text,
  with every value kept, unlisted ones included. The unlisted values are now
  blanked on that path too, so the report is true there as well. For a repeated
  `code_value` that is what R does.

  **A code list now applies only to a text or Categorical column, as in R**,
  whose codes step runs only on a character or factor column. A column typed
  `integer`, `number`, `boolean` or `date` keeps its values. Matching those
  values against the text of `codes.csv` used to blank every one of them
  without a report, where R leaves the column as it is.

* **`accept_suggestion()` refuses an `iri` that is only the `REVIEW:`
  marker.** Hub queue item **B-220**, the mirror half of metasalmon's
  **B-219** (metasalmon pull request #165). It checked that `iri` was not empty
  before stripping the marker, so
  `accept_suggestion(review, column, role, iri="REVIEW:")` passed the check.
  So did every other spelling `_strip_review_iri()` removes: in any case, after
  leading spaces, tabs or newlines, and with whitespace after the colon. The
  accept recorded an IRI that named no term. Measured on `85ebbb0`,
  `apply_sdp_semantics()` then cleared the slot's `term_iri`, leaving its
  `term_type` in place, marked the retrieved candidate `not_selected`, and
  wrote an `accepted` row with an empty `iri` to `semantic_suggestions.csv`.
  The next `review_semantics()` does not queue that row, so the slot came back
  undecided. The check now reads the value after the strip, which is the value
  the decision records, and the refusal says that the marker was removed and
  nothing followed it. An `iri` with a term after the marker is accepted as
  before and recorded without the marker. `apply_sdp_semantics()` is
  unchanged.

* **`detect_semantic_term_gaps()` no longer reports an ontology gap for a slot
  the reviewer has just filled by hand.** Ported from metasalmon pull request
  #146 (hub queue item **B-176**), as hub queue item **B-216**.
  `apply_sdp_semantics()` records a hand-picked accept, an
  `accept_suggestion(iri=...)` whose IRI no retrieved candidate carries, as a
  row of its own in `semantic_suggestions.csv`, with `source` `user`. The
  detector counted that row as retrieval evidence. Its blank `search_query`
  made it a target of its own whose only candidate was not `smn`. So when the
  post-review file was passed as `suggestions`, the output gained one more
  gap row than the pre-review file gave, carrying the hand-picked IRI as
  `top_non_smn_iri`. `render_ontology_term_request()` drafts a term request
  from a gap row and `submit_term_request_issues()` files it, so a false gap
  could have been sent to an ontology's maintainers.
  The detector now drops recorded rows before it derives anything from the
  table, embedded LLM assessments included, so the post-review file yields
  exactly the gap rows the pre-review file did, and a real non-`smn` gap on the
  same slot is still reported. A hand-picked IRI under `w3id.org/smn/` never
  showed the defect, because the detector counts that namespace as `smn`.

* **`review_metadata()`, the four `set_sdp_*()` setters and the blank-required
  check in `validate_salmon_datapackage()` read the schema the settings
  select, and the metadata files are written in that schema's field order.**
  Hub queue item **B-215**, the port of metasalmon's **B-175**
  (metasalmon pull request #145). They read the bundled schema under every
  setting. So a schema selected with `set_sdp_schema_source()` or
  `set_sdp_schema_base_url()`, or with `METASALMONPY_SDP_SCHEMA_SOURCE` or
  `METASALMONPY_SDP_SCHEMA_BASE_URL`, reached the package writers and none of
  these. Measured on `fc5d16f` with a selected schema that adds one required
  `dataset.csv` field: the writers' field list included it, `review_metadata()`
  did not report it, `set_sdp_dataset()` refused it as "no such field", and the
  blank-required check did not name it. All four settings were silently
  ignored. Now they read the schema the settings select, as the writers do:
  from this process's schema cache once a writer has loaded it, and otherwise
  by loading it once.

  Under a selected schema, the metadata files are now also written the way
  metasalmon writes them. The setters, `write_salmon_datapackage()` and
  `apply_sdp_semantics()` all align each file to the fields that schema
  declares, in its order, with any other column after them. So a field the
  schema declares mid-list is written in place rather than last, and a setter
  call, a fresh write or an apply adds any declared column the file lacks, as
  an empty column. A rebuild or an apply therefore keeps the bytes a setter
  wrote.

  Under the shipped settings, no written byte changes, because the declared
  order is the order these files always had. `review_metadata()` and the
  setters still read the bundled copy and contact no network, as
  `review_metadata()` documents.

  One consequence follows the writers' loader. With
  `set_sdp_schema_source("remote")` and no network, `review_metadata()`, the
  setters, `validate_salmon_datapackage()` and `apply_sdp_semantics()` now
  raise `SdpSchemaError` where they used to read the bundled copy. This closes
  R-shipped-first lag and is not a deliberate difference, so it opens no
  `PARITY.md` row.

* **Naming a shortlisted candidate's IRI in `accept_suggestion(iri=...)` now
  writes that candidate's `term_type`.** Hub queue item **B-222**, the port of
  metasalmon's **B-221** (metasalmon pull request #166). The accept was
  recorded on the slot's first row. `apply_sdp_semantics()` takes `term_type`
  from the row a decision sits on only when that row carries the accepted IRI,
  and writes `skos_concept` otherwise. So hand-picking the IRI of a candidate
  below rank 1 wrote `skos_concept`, whatever that candidate was. The review
  rebuilt from the package replays the same decision on the candidate's own
  row, and re-applying it wrote the candidate's type, so one decision changed
  `column_dictionary.csv` and `datapackage.json` between two applies. Measured
  on `ed5e22e` with an `owl_class` candidate at rank 2: the first apply wrote
  `skos_concept` and the re-apply `owl_class`. An `iri` that a candidate in the
  review's shortlist carries, compared trimmed and without the `REVIEW:`
  marker, is now recorded on that candidate's row. It is the same decision as
  `rank=<its rank>`, and applying, rebuilding and re-applying it writes the
  same bytes.

  A candidate stored with the `REVIEW:` marker on its IRI now writes its own
  `term_type` too, by `iri=` and by `rank=` alike. The writer compared that
  stored IRI, marker and all, with the unmarked IRI the decision records, so it
  never recognised the candidate and wrote `skos_concept`. The selection and
  the writer now read a candidate's IRI through `_strip_review_iri()`, the
  rendering the decision record in `semantic_suggestions.csv` already matched
  rows by. metasalmon's fix also changed how its record reads that IRI, to
  trim it; the record here already did, so that part needs no port. An IRI
  that no candidate in the shortlist carries still writes `skos_concept`, as
  before. That includes hub item **B-176**'s case, ported here as **B-216**: a
  term the reviewer typed, whose type nothing records.

* **`review_metadata()` reports a placeholder in an IRI field once, and the
  call it prints for that row runs.** Hub queue item **B-212**. A
  `MISSING METADATA:`, `MISSING DESCRIPTION:` or `REVIEW REQUIRED:`
  placeholder in `tables.csv`'s `observation_unit_iri`, or in a measurement
  column's `term_iri`, `property_iri`, `entity_iri` or `unit_iri`, came back
  as two rows. The scan's field loop reported it with reason `placeholder`, as
  it does a placeholder in any field. The check for a blank one of those
  fields then reported it again with reason `iri`, because its test counts a
  placeholder as unfilled. The `set_sdp_table()` or `set_sdp_column()` call
  printed for the row named the field twice, and Python refuses to compile a
  call that repeats a keyword argument. Measured on `70fa8fd`, with one
  placeholder planted in each of those two files: two rows for each field, and
  both printed calls failed with *keyword argument repeated*. Each field now
  comes back once, as a placeholder, and the console's count of fields still
  blocking strict validation counts it once. A blank IRI field is still
  reported once with reason `iri`, and so is one still carrying a `REVIEW:`
  marker.

  The scan now keeps one row per field of each metadata row, and the first
  check to report a field keeps it. So the same holds whichever two checks find
  one field. Measured on `70fa8fd` under a selected schema that calls
  `unit_iri` required, a blank one came back as `required` and as `iri`, and
  its call failed the same way; it now comes back once, as `required`. No
  shipped schema calls an IRI field required, and nothing in this package
  writes a placeholder into an IRI field, so only a hand-edited package reached
  either. `tests/test_sdp_field_setters.py` runs the printed calls for the
  placeholder, blank and `REVIEW:` states, and the placeholder state failed on
  the scan as it stood. metasalmon's scan has the same defect, which is hub
  item **B-211**. A defect the two packages share is not a deliberate
  difference, so this opens no `PARITY.md` row.

* **`read_sssom_mapping_set()` now reads a canonical SSSOM/TSV file, which
  leaves the built-in prefixes out of its `curie_map`.** Hub queue item
  **B-234**, the mirror half of metasalmon's **B-233** (metasalmon pull
  request #162). The reader looked every CURIE prefix up in the file's own
  `curie_map` and refused any it did not find, so `skos:exactMatch` in a file
  that did not declare `skos` stopped with *uses unknown CURIE prefix 'skos'*.
  The SSSOM specification allows exactly that file: `owl`, `rdf`, `rdfs`,
  `semapv`, `skos`, `sssom`, `xsd` and `linkml` are built-in, they "MAY be
  omitted from the curie_map", and a canonical SSSOM/TSV writer "MUST NOT
  include" them. As `mapping_justification` is required and is always a
  `semapv:` CURIE, every canonical file with a mapping in it was refused. The
  eight are now accepted undeclared. Every other prefix still has to be
  declared, since SSSOM/TSV parsers "MUST reject a file with undeclared,
  non-built-in prefix names", and the match is exact, so `SKOS` is not a
  built-in.

  One kind of file that used to be accepted is now refused: a `curie_map` that
  declares a built-in prefix with a different expansion, such as `skos` with
  `https://www.w3.org/2004/02/skos/core#`. The specification says a declared
  built-in "MUST point to the same IRI prefixes" as its table, and the old
  reader, which knew no built-ins, read such an entry as an ordinary
  declaration. The rule sits with the other CURIE checks, so it holds in
  `validate_sdp_sssom()` and for an in-memory set passed to `write_sdp_sssom()`,
  which is refused before anything is written, and `validate=False` skips it
  as it skips them. The rules are in the model's Identifiers section and the
  table in the introduction's IRI prefixes section
  (<https://mapping-commons.github.io/sssom/1.0/spec-model/#identifiers>,
  <https://mapping-commons.github.io/sssom/1.0/spec-intro/#iri-prefixes>),
  unchanged in the SSSOM 1.1 draft.

* **`suggest_semantics()` searches each distinct query, role and sources
  tuple once, where it searched once per target.** Hub queue item **B-243**,
  the port of metasalmon's **B-56** (backlog #56, metasalmon pull request
  #164). Targets repeat a tuple whenever tables share a column or columns
  fall back to the same unit query: four tables carrying the same two columns
  are 40 targets and 9 distinct tuples, and all 40 were searches. Now 9 are.
  A `search_fn` you supply is therefore called fewer times, and a counting or
  logging one will see it. What each target gets is unchanged. Measured
  against `main` `ba1b54a`, the object `suggest_semantics()` returns, every
  attribute included, is equal to before on that fixture and on the bundled
  example package, whose 35 tuples are all distinct and still make 35 calls.
  The saving lasts for one call only, so it is not a cache and never outlives
  a change of settings. An answer whose diagnostics say a source did not
  answer is never reused, and the next target with that tuple searches again,
  as `find_terms()` already refuses to cache a degraded lookup. The LLM
  review's retry searches are unchanged.

* **A line under a released `CHANGELOG.md` heading that the release does not
  contain now fails a check.** Hub queue item **B-201**, the pair of the hub's
  **B-200**. AGENTS.md's *Releases* section now carries the rule metasalmon's
  gained on 2026-09-16: a change merged after the commit that bumped the
  version, and before that version's tag exists, goes under `## Unreleased`.
  `scripts/check-changelog-window.py` is its mechanical form. For each
  released heading it finds the bump commit, which is the `vX.Y.Z` tag or,
  before the tag exists, the first commit on `main` whose `pyproject.toml`
  reads the version. It reports every line under the heading that the section
  did not hold there and that `git blame` gives to a commit that is not an
  ancestor of it. The new `changelog-window` workflow runs it on every pull
  request, and AGENTS.md names it as the step before dispatching the Release
  workflow. `MANIFEST.in` keeps it and its tests out of the distributions.

* **`review_metadata()`'s console counts an IRI field reported as a
  placeholder as an IRI, so it points at `review_semantics()` whenever an IRI
  field is a gap.** Hub queue item **B-244**, the port of the footer half of
  metasalmon's **B-211** (metasalmon pull request #170). The scan keeps one
  row per field (hub item **B-212**, above), so a placeholder in an IRI field
  keeps its `placeholder` row and gets no `iri` row. The footer counted IRI
  gaps by the reason a row kept, so that field fell out of the count, and when
  every IRI gap was a placeholder the footer dropped its line pointing at
  `review_semantics()`. Measured on `66ad1a3`, on a package whose only gaps
  were `MISSING METADATA:` in `tables.csv`'s `observation_unit_iri` and
  `REVIEW REQUIRED:` in a measurement column's `unit_iri`: both rows came back
  as `placeholder`, and the footer read *2 fields still block strict
  validation.* with no IRI line. It now counts the rows whose field ends in
  `_iri`, as metasalmon's footer does, and adds *2 of them are IRIs --
  review_semantics() shows candidates for any that have them.* Every row the
  old count found has such a field, so the count only gains IRI fields
  reported under another reason: a placeholder, or `required` under a selected
  schema that calls an IRI field required. The rows `review_metadata()`
  returns and the calls it prints do not change.

* **`create_sdp()` with its defaults no longer raises once two targets get
  search candidates.** Hub queue item **B-370**. Every `find_terms()` answer
  carries its per-source diagnostics in `attrs["diagnostics"]`, a DataFrame.
  The retrieval loop in `suggest_semantics()` copied each answer with its
  `attrs`, and `pd.concat()` compares its inputs' `attrs` whenever every input
  has some. A DataFrame there has no single truth value, so the call raised
  `ValueError` as soon as two targets got candidates. `create_sdp()` and
  `infer_dictionary(seed_semantics=True)` seed through that loop with
  `find_terms()` as the search, so both raised on any table a search could
  answer for two targets, and so did `suggest_semantics()` with its default
  search or with a `search_fn` whose answers carry a DataFrame in `attrs`.
  Measured on `main` `380a7a4`, with every search source patched and the
  network refused, each of those raised under pandas 3.0.6 in both dependency
  legs, and under 2.2.3 and 1.5.3 with core dependencies, and each now
  completes.

  The loop's own copy of each answer now drops the answer's `attrs`, so the
  candidate frames reach `pd.concat()` without them. The answer itself is not
  touched, and what a caller reads from `find_terms()`'s `attrs` is
  unchanged. One consequence is observable: when exactly one target got
  candidates, the `semantic_suggestions` frame inherited that one search's
  diagnostics in its own `attrs`, and it now carries none, as it already did
  whenever the answers carried no `attrs`. With `llm_assess=True`, the
  review's retry merge raised the same way on `main` when the first pass left
  one candidate frame. It completes now, because the frame it merges into no
  longer carries `attrs`.

* **`apply_salmon_dictionary()` gives a coded column the labels in
  `codes.csv`'s `code_label`.** Hub queue item **B-274**. metasalmon applies a
  code list with `factor(x, levels = code_value, labels = code_label)`, so a
  coded column's levels are its labels. Here no coded column ever carried one.
  The relabel called `rename_categories` on the Series rather than on its
  `.cat` accessor, and the `AttributeError` fell into an `except` marked
  defensive, which turned the column into text holding the code values. Under
  the `categorical` role the block after it then rebuilt the categories from
  the code values, which would have blanked every label had one been applied.
  Measured on `main` `e089b86` under pandas 3.0.6, 2.2.3 and 1.5.3, codes `N`
  and `W` labelled `Net` and `Weir` came back as `N` and `W`, and a Categorical
  of integers `[1, 2, 3]` against integer code values `[1, 2]` came back
  `[nan, nan, nan]` under the `categorical` role, the listed values blanked with
  the unlisted one.

  A coded column is now a Categorical whose categories are its labels, in
  code-list order, under either role, and the `categorical` role keeps them.
  Where pandas and R part, it follows R's `factor()`, measured on metasalmon
  `11c770c`: two codes sharing a label share one category, a repeated code
  value takes its first row's label, and an ordered Categorical stays ordered.
  A code whose label is missing or blank gets a missing level in R, which
  prints and writes as `NA`; pandas has no missing category, so its values
  become missing, unreported, as in R. A value missing from the code list still
  becomes missing, and B-241's warning still names it. Without a `code_label`
  column the code values serve as labels.

  A failure that is left is reported. The one found is a data frame that
  repeats the column's name, whose values in both columns were all blanked;
  they are now kept, as text, with a `RuntimeWarning` naming the column. R
  refuses such a data frame, and what this package should do with one is hub
  item **B-397**'s.

* **The semantic review no longer records, by any route, an accept whose IRI is
  empty or still a `REVIEW:` marker.** Hub queue item **B-247**, the mirror half
  of metasalmon's **B-246** (metasalmon pull request #199). **B-220** closed one
  route, `accept_suggestion(iri=...)`. Three more stayed open, and one message
  misdirected. Each was measured on `main` `c7be120`:

  - `review_semantics()` queued a shortlisted candidate whose `iri` was only the
    marker, because it tested only that the text of `iri` was not empty, and
    `accept_suggestion(rank=1)` then recorded `decision_iri` `''` for
    `"REVIEW:"`, `"REVIEW: "` and `"review:"`. Such a candidate is no longer
    queued. In a slot that held one, the candidates after it now rank one place
    higher, as they already did after a candidate with an empty `iri`. A review
    saved by an earlier version, or edited by hand, can still hold one, so
    `rank=` now refuses a candidate whose IRI names no term.
  - A recorded `accepted` row whose `iri` was only the marker came back in the
    next review as an accept with `decision_iri` `''`, and its slot left the
    default queue as decided. This had been read and not run; that is its first
    measurement here. It is no longer replayed, so the slot is asked again. A
    recorded reject is still replayed from such a row, and now from one whose
    `iri` is empty too, because rejecting a slot names no candidate: a slot whose
    only candidate had an empty `iri` used to lose its rejection and reason from
    `include_filled=True`. The console prints no accept call for such a
    candidate, since the call would be refused.
  - The strip removes one marker, so `accept_suggestion(iri="REVIEW:REVIEW:")`
    recorded the IRI `REVIEW:`, and so did `rank=1` on a candidate carrying it,
    although the docstring of `_strip_review_iri()` says the marker never
    survives a decision. An `iri` that is still a marker once one is removed is
    now refused, with its own message, a shortlisted candidate carrying one is
    not queued, and `rank=` refuses one that a review still holds.
  - `review_semantics()` listed a suggestion row with no IRI under *"Some
    suggestions target fields this review cannot decide"*, naming a field the
    review does decide, and said to edit it in the metadata CSVs directly. A
    package where an accept before B-220 recorded an empty IRI printed that on
    every review. A row with no IRI offers nothing to accept, and it is now
    dropped without a message. Fields the review cannot decide are still listed.

* **A declared `datetime` value that its offset carries before year 1 or after
  year 9999 is read, where reading or validating its package raised.** Hub
  queue item **B-388**. `parse_datetime_token()` builds the wall clock a token
  spells and then applies the token's UTC offset, and a `datetime` holds years
  1 to 9999. So `0001-01-01T00:00:00+01`, an hour before year 1, and
  `9999-12-31T23:00:00-02`, an hour after year 9999, raised
  `OverflowError: date value out of range`. `convert_declared_tokens()` raised
  with it, and so did `read_salmon_datapackage()` and
  `validate_salmon_datapackage()` on a package whose declared `datetime`
  column held one, with a message that named neither the column nor the value.
  Measured on `main` `c7be120` under pandas 3.0.6, 2.2.3 and 1.5.3.

  readr reads these tokens, and metasalmon reads and validates a package
  holding each.

  Such a token now parses to that instant, as a `numpy.datetime64` at
  microsecond resolution. No `datetime` holds it, and pandas 1.5 cannot hold it
  in a `Timestamp`. What a read returns depends on pandas. pandas 3 reads the
  column as `datetime64[us]`, where the value prints as
  `Timestamp('0-12-31 23:00:00')`. Older pandas keep the object column the
  reader already used for an instant outside their nanosecond range, with the
  `numpy.datetime64` in it. A token whose instant a `datetime` holds reads as
  it did.

  A coded `datetime` column is compared with its codes by metasalmon's key for
  these instants, `0000-12-31T23:00:00.000000Z` and
  `10000-01-01T01:00:00.000000Z`, and the validator names that key when a code
  is missing, as metasalmon's does. `format_datetime_token()` now reads the
  calendar fields of every instant after moving it into the 400-year Gregorian
  cycle that starts at the epoch, which leaves the key of every instant a
  `datetime` holds unchanged.

  Two paths do not yet handle such a value: writing it back out, and
  validating an observation structure that binds its column.

* **The ICES helpers warn when the request fails, so an empty result no longer
  hides an outage.** Hub queue item **B-378**, the mirror half of metasalmon's
  **B-377**. `ices_code_types()`, `ices_codes()`, `ices_find_code_types()` and
  `ices_find_codes()` returned the same empty DataFrame for a request that
  failed as for an answer with no rows, and nothing warned, so during an outage
  a caller asking for a code list was told there was none. `_safe_json()` did
  record the failure, but only in a sink a caller installs, and these helpers
  installed none. Measured on `main` `c7be120` with the request mocked, all
  four gave an empty DataFrame and no warning for a refused connection and for
  an HTTP 503 alike.

  A refused connection, an HTTP error status, a timeout, or an answer that is
  not JSON now gives a `RuntimeWarning` that names the request, with any secret
  in it redacted, and says what failed. It names them in metasalmon's order:
  that the request failed, the request, the failure, and that the empty result
  says nothing about what ICES holds. The result is still the empty DataFrame,
  and an answer of `[]` still gives it with no warning. A timeout also keeps
  the warning it already had. It is a warning and not an error because the
  return value does not change, which is the choice metasalmon made.

  An answer with an empty body is a failed request too, including where curl
  is on `PATH`. `_safe_json()` asks again through curl when urlopen's answer
  cannot be parsed, and it read curl's empty output as no answer rather than
  as a failure, so the helpers gave no warning and `find_terms()` read the
  source as answered. It now records the failure, as its urlopen path and
  metasalmon already did.

  **The sinks `_safe_json()` records a failure into are now per thread.** They
  were one stack for the process, so on two threads one call could remove the
  other's sink, and a failure reached whichever sink had been installed last.
  A failed request could then lose its warning, and, by reading, a concurrent
  `find_terms()` call could record a source that failed as answered. A failure
  now reaches only a sink installed on the thread that signalled it, which is
  the scope an R handler has.

* **A `codes.csv` row with no code value gets no semantic suggestions, and the
  review no longer queues a slot it could not address.** Hub queue item
  **B-277**, the mirror half of metasalmon's **B-276**, ruled by Brett
  2026-09-25. The codes schema lets a row leave `code_value` empty when it
  supplies `vocabulary_iri`, and defines `term_iri` as the term that
  `code_value` represents, so such a row has no code value for a term to
  represent. Target discovery still gave it a code-level target, keyed
  `…/nan` (or `…/` for empty text) where metasalmon keyed it `…/NA`, so
  `suggest_semantics()` and `create_sdp()` wrote suggestions for it and
  `review_semantics()` queued a slot whose printed calls refused as ambiguous
  wherever the column had its own slot of the same role.

  - Discovery now forms no target for such a row, in any role, so no key is
    formed for it either. A row of the same column that has a code value keeps
    its targets. Empty means a missing value (`NaN`, `pd.NA`, `None`) or text
    that is blank once trimmed of what R's `trimws()` trims; the texts `NA`
    and `nan`, and U+00A0, are code values.
  - `review_semantics()` leaves such a row out of the queue when a
    `semantic_suggestions.csv` written before this change still carries its
    candidates, whichever key spelled its empty value, with
    `include_filled=True` too, and replays no decision recorded on it. The rows
    stay in the file.
  - Every call the review prints for such a column now runs. Where the row was
    the column's only code, the call for the column's own slot no longer needs
    `code_value`. Paste calls from a fresh `review_semantics()`.

  This closes R-shipped-first lag and opens no `PARITY.md` row.

### Changed

* **`write_sdp_sssom()` writes canonical SSSOM/TSV, so every mapping set's
  bytes change, and with them every `mapping-sets.json` sha256** (hub queue
  item **B-351**, the mirror half of metasalmon's **B-350**, which landed in
  metasalmon pull request 273; ruled by Brett 2026-09-25 for the next minor
  version, both packages together). The metadata block now has no space after
  `#`, writes a scalar plain unless a YAML reader would read it back as
  something other than the same string (so `sssom_version: "1.1"` stays
  quoted), puts `curie_map` second as the MappingSet slot table does, writes a
  multivalued slot as a block sequence, and leaves built-in and unused prefixes
  out of `curie_map`, leaving the slot out entirely when nothing is left. In
  the table, a cell is quoted only when it contains a double quote,
  `confidence`, `reviewer_agreement` and `similarity_score` are rounded to at
  most three decimals, and a missing value sorts before a present one. Slots
  are not condensed, because condensation is the inverse of propagation, which
  this profile does not do. `read_sssom_mapping_set()` reads every file it
  writes: it now accepts a set with no `curie_map`, decodes a quoted key (the
  writer quotes a prefix YAML would read as a boolean or a null, such as
  `on`, as R's does) and strips RFC 4180 quoting from a well-formed quoted
  cell, while a cell an earlier version wrote with a bare `"` inside it still
  reads byte for byte, and `validate_sdp_sssom()` still accepts a package in
  the earlier form.

  The two packages write byte-identical mapping sets again, and `PARITY.md`
  row 11 records the window B-350 opened and its closing.

* **`fetch_salmon_ontology()` takes `timeout_seconds`, 30 by default, and caches
  in a persistent per-user directory, as metasalmon does.** The follow-ups that
  converged the two fetchers' remaining differences on 2026-09-26; each was
  shown failing before the change in `tests/test_ontology_fetch.py`.

  1. **`timeout_seconds`** (default 30, metasalmon's default) bounds the
     connection, each wait for the server's bytes and the whole transfer,
     where every request had a fixed 15 s. It is the last parameter, so a call
     that passes `fallback_urls` by position still works. The transfer bound
     is the package's own: requests bounds only each wait for bytes, where
     curl's transfer timeout, which metasalmon's `httr::timeout()` sets,
     bounds the whole operation, so a server that kept sending slowly was cut
     off there and not here (Codex's review of pull request 75). The body is
     now streamed and read against a deadline `timeout_seconds` after the
     request began, and running past it is that URL's failure, worded as curl
     words it.
  2. **The default `cache_dir` is a persistent per-user cache** in the
     locations R's `tools::R_user_dir()` uses for metasalmon's:
     `$XDG_CACHE_HOME/metasalmonpy/ontology` when `XDG_CACHE_HOME` is set, on
     every platform as in R, and otherwise
     `~/Library/Caches/metasalmonpy/ontology` on macOS,
     `%LOCALAPPDATA%\metasalmonpy\ontology` on Windows and
     `~/.cache/metasalmonpy/ontology` elsewhere, found with the standard library
     alone. It was `metasalmonpy-ontology-cache` under the system temporary
     directory, where a copy an ETag could have let a later session reuse did
     not survive a reboot. Copies there are no longer read, and you can delete
     the directory.

* **The repository no longer declares a `data/ontology` checkout that no clone
  can produce.** Hub queue item **B-337**. `.gitmodules` declared one
  submodule, `data/ontology`, whose url `../dfo-salmon-ontology` resolves
  against this repository's remote to
  `salmon-data-mobilization/dfo-salmon-ontology`, which does not exist; there
  was never a gitlink, so git never read it. Three more tracked files assumed
  the checkout, and all four came over from a website project in the initial
  commit. Removed: `.gitmodules`; `.pre-commit-config.yaml`, whose only hook ran
  `scripts/validate-term-tables.R` for files under
  `data/ontology/release/artifacts/term-tables/` and so could never run; that
  script; and the two `.quartoignore` lines for the path. Removing the hook
  removes a check, although not one that ever ran. `devenv.nix` also stops
  installing pre-commit and telling you to run `pre-commit install`, because
  with no configuration file pre-commit refuses every commit. Nothing in the
  package reads the path. `tests/test_repository_config.py` failed before the
  change: every submodule `.gitmodules` declares must have a gitlink, and no
  tracked configuration or code may name the path.

* **`fetch_salmon_ontology()` fetches the Salmon Domain Ontology (smn) by
  default, as metasalmon does.** Hub queue item **B-423**; Q71 clause 1, ruled
  by Brett on 2026-09-26: smn should be the default starting point, so this
  package moves. The default `url` is now `https://w3id.org/smn/` and its
  fallback `https://w3id.org/smn`. The old default, a gcdfo Turtle file at
  `dfo-pacific-science.github.io/dfo-salmon-ontology/ontology/dfo-salmon.ttl`,
  answered 404 when measured on 2026-09-25 and again on 2026-09-26, so every
  bare call made one failing request and was answered by its gcdfo fallback. A
  bare call now returns smn where it returned gcdfo; to fetch gcdfo, name it:
  `fetch_salmon_ontology(url="https://w3id.org/gcdfo/salmon")`. The module and
  function docstrings name smn.

  **When every URL fails, the call now warns and returns the copy it holds for
  a URL it tried under the `accept` it asked for, if that copy is still
  eligible, and raises when it holds none** (Q71 clause 2 as Brett clarified
  it on 2026-10-03: "if the cache matches the requested ontology and refresh
  fails, continue with a warning. Do not use unrelated, mismatching or
  otherwise known-stale caches"; metasalmon's B-422 is the twin). It used to
  raise whatever it held. A copy of another ontology, a copy fetched under
  another `accept`, a copy in the layout before B-336 and a copy known to be
  stale are never returned, and are left on disk. A copy is known to be stale
  once a replacement for it has arrived, which marks it superseded in a
  `<key>.ttl.invalid` file before the replacement is written (the marker goes
  when the replacement and its validators are complete, so an interrupted
  replacement cannot revive the old bytes), or once a 304 for it carries an
  ETag contradicting the one it was sent, which marks it too; a 304 with no
  ETag, or with a weak form of the tag it was sent, confirms it. A failed
  refresh alone never makes a copy stale, and neither does its age. A body
  that breaks part-way is now that URL's failure, as it is under metasalmon,
  where it fails inside `httr::GET()`, so the next URL is tried; it used to
  raise out of the call. `tests/test_ontology_fetch.py` pins the default, the
  warning, the isolation and the staleness rules, each shown failing before
  the change; their twins are metasalmon's Q71 tests.

* **A candidate row carries only the target's 19 columns, a retrieval query is
  trimmed as R trims it, and a role with no source is not searched.** Hub
  queue item **B-327**: the last three points on which
  `semantics._retrieve_semantic_target_candidates()` differed from
  metasalmon's `.ms_retrieve_semantic_target_candidates()`, found while
  checking what the review-packet exporter's re-retrieval can reach. **(1)**
  The retriever copied every key of a target onto its candidates, and a
  discovered measurement or categorical target carries a 20th, `unit_label`,
  so `suggest_semantics()`'s suggestions, `semantic_suggestions.csv` and a
  review packet built from them carried a column metasalmon's never do; it
  now stamps only the frozen 19, as R does, and nothing read the column from
  a candidate row. **(2)** The query is trimmed of space, tab, CR and LF before
  it is searched and recorded. **(3)** A role whose source list is empty -- an
  explicit, empty allowlist -- is not searched at all, where `search_fn` used
  to be called with no sources and its answer filtered to nothing. Only (1)
  changes `suggest_semantics()`'s output today, so its pinned capture
  (`tests/data/semantics/suggest-semantics-pinned.json`, taken under B-382) was
  re-captured, and the one difference is the dropped column. Not a
  `PARITY.md` row: an unregistered difference closed.

* **`create_sdp()` and `write_salmon_datapackage()` no longer write a licence
  placeholder.** A blank `license` in `metadata/dataset.csv` used to be filled
  with *"MISSING METADATA: add dataset license (for example, CC-BY-4.0)."*, and
  it now stays blank. This is the writer half of making the dataset licence
  recommended rather than required in the SDP specification
  ([smn-data-pkg PR 12](https://github.com/salmon-data-mobilization/smn-data-pkg/pull/12);
  Brett, 2026-09-26: most datasets assign none). A blank licence states that
  none was granted, and `datapackage.json` then carries no `licenses`, just as
  it carried none for the placeholder. The other prompts are unchanged, because
  they fill fields the schema requires. metasalmon makes the same change on
  its `spec/licence-optional` branch, so this mirrors it and opens no
  `PARITY.md` row.

  **A package written before this change keeps its placeholder,** and strict
  validation refuses it, as it always has. State the licence the publisher
  granted, or clear the field with `set_sdp_dataset(path, license=pandas.NA)`,
  which passes once the licence is optional. Neither a placeholder nor a
  `REVIEW:` marker ever becomes a `datapackage.json` `licenses` entry: the
  placeholder is left out, and the writer refuses the marker.

* **The SDP schema pin and the vendored bundle move to the `sdp-0.3.2`
  release, together and byte for byte.** Hub queue item **B-199**, the
  metasalmonpy half of metasalmon's B-198 (metasalmon pull request #148).
  `sdp-0.3.2` is the first smn-data-pkg release carrying Brett's Q-51 ruling
  of 2026-09-16, and on 2026-09-23 he ruled that the pin names a release tag
  for it rather than a commit. `SDP_SPEC_TAG`, and with it
  `DEFAULT_SDP_SCHEMA_BASE_URL`, now names the `sdp-0.3.2` tag in place of
  `sdp-0.3.0`, the tag metasalmon pins. Every file the remote loader fetches
  -- the six metadata schemas, the v0.3 profile and `sdp.rules.yaml` -- is
  re-vendored from that tag with `git cat-file blob`, never edited by hand.
  Three of the eight change: `dataset.schema.json`, the profile and the rules.
  `sdp-0.3.2` is a patch release, so the profile keeps its `v0.3` path, and
  the profile, rules and schema URIs a written `datapackage.json` carries do
  not change. `METASALMONPY_SDP_SCHEMA_BASE_URL` and
  `set_sdp_schema_base_url()` still override the pin.

  What a user can observe:

  - **metasalmonpy writes `sdp-0.3.2`.** A package written with a blank
    `spec_version` declares `sdp-0.3.2` in `metadata/dataset.csv` and in
    `datapackage.json`'s `sdp.specVersion`, because both are read from the
    bundle's rules `version`. `SDP_PROFILE_VERSION` reads it, and
    `migrate_sdp_methods()` stamps it too.
  - **Re-writing a package stamped `sdp-0.3.0` prints a note, not a
    warning.** Every package metasalmonpy 0.5.0 wrote says `sdp-0.3.0` in
    `dataset.csv`, and `write_salmon_datapackage()` warned whenever that
    value differed from the loaded schema's. A difference in the patch number
    alone now prints a note to standard output instead, because a patch
    release keeps the profile (Brett, 2026-09-27; metasalmon makes the same
    change with `cli::cli_inform()`). A declared version whose major or minor
    number differs, or that is not an `sdp-<major>.<minor>.<patch>` label,
    still raises the `UserWarning`. Either way the package carries both
    values; clear `spec_version` to adopt the loaded version.
  - **A licence is recommended, not required.** The bundled
    `dataset.schema.json` drops `constraints.required` from `license` and
    marks it `sdp:requirement: recommended` (smn-data-pkg pull request 12).
    Under the default options `validate_salmon_datapackage(require_iris=True)`
    accepts a blank licence, a `require_iris=False` run no longer warns that
    it is blank, and `review_metadata()` no longer lists it. This is the
    release the licence entry above was waiting for. A placeholder in the
    field is still refused, as in every field.
  - **The schema in use admits the ISO instant.** `temporal_start` and
    `temporal_end` carry
    `^(\d{4}|\d{4}-\d{2}-\d{2}|\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z)$` in
    both the pinned and the vendored bundle. That is the spelling this package
    has written for a typed instant since B-145, so for a four-digit year the
    package and the profile no longer disagree. No validation outcome changes
    from the pattern alone, because nothing here reads `constraints.pattern`
    yet (hub item B-205).
  - **The hints for three fields change.** When a placeholder carries no
    instruction of its own, such as a bare `MISSING METADATA:`,
    `review_metadata()` takes its hint from the schema's field description.
    `temporal_start` now reads "Start of the period covered by the dataset: a
    year, a date, or an ISO 8601 instant in UTC.", `temporal_end` reads the
    same with "End", and `license` reads "Reuse license: an SPDX-style
    identifier, a license name, or a URL. Leave blank when none has been
    granted."

  **Online and offline sessions now load the same bytes.** The vendored
  bundle matches the pinned tag again, and a new manifest,
  `data/sdp-bundle-manifest.json`, shipped in the wheel, names the tag, its
  commit and the SHA-256 of each vendored file, as metasalmon's does; an
  offline test fails when a vendored file disagrees with it.

* **The first retrieval pass gives the shortlist metasalmon gives.** Hub queue
  item **B-382**, the last of the S16 convergence items that precede the
  shared review-packet contract: B-327's exporter re-retrieves each pass-1
  target through the same retriever, so a pass-1 shortlist has to be the one
  metasalmon builds. B-363 moved retrieval into
  `semantics._retrieve_semantic_target_candidates()` and gave the second pass
  metasalmon's rule. The first pass now takes it too, on the three points where
  it differed.

  1. **Duplicates are candidates, not `(source, iri)` pairs.** A shortlist is
     deduplicated by metasalmon's candidate identity
     (`_semantic_candidate_identity()`), so two IRI-less candidates from one
     source that differ in any fingerprint column (label, definition, match
     type, role hints and the rest) are both kept, where the old key kept the
     first. An exact repeat is still dropped.
  2. **A missing score stays missing and sorts last.** It used to be filled
     with 0 before the role-hint bonus was added, so an unscored candidate
     carrying a matching hint (0 + 0.35) outranked a scored one at 0.30.
  3. **The depth is floored at 1.** `max_per_role=0` used to keep no
     candidate for any target; it keeps one, as metasalmon does.

  So `suggest_semantics()` returns different shortlists wherever a search
  answer holds IRI-less candidates or an unscored one, and wherever the depth
  is 0. `PARITY.md` row 39 is amended to say pass 1 no longer differs.

* **A target's shortlist comes through one function, and a second retrieval
  pass merges into the first the way metasalmon merges it.** Hub queue item
  **B-363** (S16 execplan, sections 2.3 and 4, ruled by Brett on 2026-09-25).
  The loop `suggest_semantics()` ran inline is now
  `semantics._retrieve_semantic_target_candidates()`, the counterpart of
  `.ms_retrieve_semantic_target_candidates()`, moved without changing its
  output. A retry's second pass now retrieves through it, so a retry shortlist
  is filtered by an explicit allowlist and ranked with the role-hint bonus, as
  pass 1 is. The merge is a port of `.ms_merge_semantic_target_candidates()`:
  the two passes sorted in C order on seven keys (`score` descending, or
  `role_hint_bonus` when there is no score, then `source`, `ontology`,
  `label`, `iri`, `retrieval_pass`, `retrieval_query`, missing values last),
  deduplicated by R's candidate identity and capped at `max(1, max_per_role)`,
  where it sorted on score alone and deduplicated on `(source, iri, label)`.
  The candidate gain a retry records is counted as metasalmon counts it. Both
  were checked against R by running it, and `PARITY.md` row 39 is amended in
  place.

* **Context documents become the excerpts metasalmon builds.** Hub queue item
  **B-364**, ruled 2026-09-25 when Brett took every recommendation in section
  10 of the S16 execplan (decision 4, section 2.7): the two packages are about
  to share one review-packet file, so a context document has to become the
  same excerpts on both sides. `llm_review.py` now mirrors
  `R/llm-semantic-helpers.R` step for step — metasalmon's extension list
  (`.ipynb` is no longer read; an unsupported or empty file is skipped with a
  warning, as R skips it); R's text extraction for text formats (UTF-8, then
  Windows-1252 with its five undefined bytes dropped, then latin-1; a
  byte-order mark discarded; CRLF and a bare CR to LF; front matter and fence
  lines dropped for `.rmd` and `.qmd` only; no whitespace collapsing, where
  this package used to fold every run into one space); 2200-character chunks
  with 200 of overlap in place of 1400 with none; R's source labels (a
  colliding basename gains its parent directory, then base R's
  `make.unique(sep = " #")`, in place of a ` [2]` counter) and chunk ids
  (`<source>#<n>`, `inline_context[<i>]#<n>`); token-overlap scoring over
  lowercase ASCII tokens of three or more characters — the count of distinct
  query tokens present in the chunk, drawn from the target's search query,
  labels and descriptions **and the candidates' labels and definitions**, where
  this package scored substring hits over the target text alone; ties broken
  on the shorter chunk, then the source label in C collation, the radix order
  metasalmon's scorer takes under hub item B-326; and four excerpts per
  target, two on OpenRouter's free tier, in place of eight. A bundle's excerpts
  are the union of its roles' picks in role order, deduplicated and cut to the
  limit, as `.ms_semantic_bundle_context_chunks()` builds them.

  `tests/test_context_parity.py` holds this package to what metasalmon's own
  functions produce on shared fixtures. Library-specific extraction for PDF,
  DOCX, spreadsheets and HTML is deliberately outside that pin and is
  **`PARITY.md` row 62**. `load_context_chunks()` keeps its signature; its
  `chunk_size` default moves to 2200 and it gains `overlap=200`.

* **The vendored SDP rules file carries the reworded SOSA Procedure rules.**
  Hub queue item **B-166**, the twin of the copy metasalmon made in its pull
  request #120. The change is Brett's ruling of 2026-09-14, landed upstream by
  hub item **B-106** as smn-data-pkg pull request 8. `data/schema/sdp.rules.yaml`
  is a byte-for-byte copy of smn-data-pkg `main`'s `schema/sdp.rules.yaml`, and
  so of metasalmon's `inst/extdata/schema/sdp.rules.yaml`. Measured 2026-09-25,
  all three are git blob `489d46a0` (md5 `f94d6c8f...`, 8506 bytes); this copy
  was md5 `3c702a37...`, the `sdp-0.3.0` tag's bytes. Nothing was hand-edited.

  `methods_are_sosa_procedures` and `row_varying_procedures_use_codes` now state
  **reachability**. A method or protocol IRI, and every `codes.csv` `term_iri`
  on a component bound with `sosa:usedProcedure`, is declared by a shared
  vocabulary and reaches a resource typed `sosa:Procedure` by a `skos:broader`
  path of zero or more steps, so a directly typed IRI passes. An asserted SKOS
  semantic relation whose other side is an `owl:Class` is refused by name, and
  estimate-type and data-quality vocabularies are never method vocabularies.
  The reasoning moved upstream to `docs/adr/0002-sosa-procedure-reachability.md`.
  The file's comments name that path, which resolves in smn-data-pkg and not in
  this package.

  Nothing this package accepts, rejects or reports changes.

* **A failed `create_sdp()` no longer destroys the sidecar it was rewriting.**
  Hub queue item **B-179**, the mirror half of metasalmon backlog **#111** (hub
  **B-111**, metasalmon pull request #119). `create_sdp()` writes three files of
  its own after the package writer has finished: `README-review.txt`,
  `semantic_suggestions.csv` and, with `include_edh_xml=True`,
  `metadata/metadata-edh-hnap.xml`. Each went through `_replace_create_output()`,
  which unlinked the existing file and then left the caller to render its
  replacement. So an abort in between left nothing at all where the file had
  been. The EDH window was the widest of the three, and wider than R's ever was:
  the whole package was read and parsed from disk *after* the old XML was gone,
  so every read or parse failure anywhere in the package destroyed it too. This
  was measured rather than inferred. An abort injected at each render step, and
  at the EDH read, removed the previous file every time. The file was absent,
  not truncated.

  All three now render to bytes first and install with
  `atomic_io.atomic_write()`, a single `os.replace` of a same-directory stage.
  So a failure while rendering, or while reading the package for the EDH XML,
  leaves the previous file byte-for-byte as it was. `_replace_create_output()`
  is deleted rather than left without callers. Its hard-link rationale is
  subsumed, because the install never opens the destination, and a new test
  pins that an external hard link keeps its content. The bytes a successful
  call writes are unchanged: each render goes through the writer its file
  already used (`Path.write_text`, `DataFrame.to_csv`, and the EDH builder's own
  write), verified by md5 on all three files against the pre-fix code.

  This matters for a file you have changed since it was written. Re-running
  `create_sdp()` regenerates all three, so the loss only hit an annotated
  `README-review.txt`, a `semantic_suggestions.csv` carrying review decisions,
  or the EDH XML of a package whose metadata has moved on. Pinned by
  `tests/test_create_sdp_sidecar_atomicity.py`, modelled on metasalmon's
  `test-create-sdp-sidecar-atomicity.R`. Every hook sits at the render and is
  keyed on content, so each test fails on the pre-fix code and passes on this
  one.

  **Scope, since the word "atomic" promises more than this delivers:** the
  stage is not `fsync`ed before the rename. That is sufficient against an
  aborted call and insufficient against a machine crash or power loss. This
  change leaves that as it was, and it is true of every caller of
  `atomic_write()`. It is hub item **B-163**, where both implementations agree.
  This is R-shipped-first lag being closed, not a deliberate difference, so it
  opens no `PARITY.md` row. Row **53** is amended in place, because it described
  the defect as present on both sides.

* **`create_sdp()` no longer seeds a code list for a date column.** Hub queue
  item **B-188**. `pandas.read_csv` reads a column of ISO dates as text, and the
  code-row seeder, `metadata.code_list_values()`, accepted any `object` or
  string column. So on the bundled 30-row sample `START_DTT` and `END_DTT` each
  carried fourteen `codes.csv` rows while the dictionary typed them `temporal`,
  and the specification's validator (`scripts/validate_package.py` in
  smn-data-pkg) reports every such row as targeting "a non-categorical or
  unknown column". metasalmon cannot write those rows: `readr::read_csv()` reads
  the same column as a `Date`, and its seeder selects only character and factor
  columns.

  The seeder now applies R's guard the way `apply_salmon_dictionary()` does
  (hub B-241): a Categorical, a string column, or an `object` column of text. An
  `object` column that mixes text with other values still seeds, as before,
  because R holds any vector with text in it as character. An
  `object` column of `datetime.date`, `datetime`, number or logical values
  seeds nothing, as a `Date`, `POSIXct`, numeric or logical column seeds
  nothing in R. Text that readr would read as a date or a date-time seeds
  nothing either. That means every present value has the date shape readr
  guesses (`2001-11-06`, `2001/11/06`), or every present value is a date-time
  that `readr::parse_datetime()` accepts. The boundary was measured against
  readr 2.2.0 and is pinned token by token in
  `tests/test_codes_target_categorical.py`. A Categorical still seeds whatever
  its values are, as a factor does in R. Text that readr reads as a time of day
  still seeds a code list. One case now differs from R. metasalmon's seeder,
  handed the same dates as a character vector rather than through readr, still
  lists them, because its guard reads the class alone. This package cannot tell
  that case apart, since `pandas.read_csv` gives it text either way.

  The role heuristic reads the same predicate (hub B-125). So a column of date
  text whose name has no time word is now typed `attribute`, where it was typed
  `categorical` and given a code list. On the bundled sample `create_sdp()` now
  seeds the same 129 rows over the same twelve columns as metasalmon, and
  `tests/test_codes_target_categorical.py` asserts R's plain condition, that no
  `codes.csv` row targets a non-categorical column, on every bundled example.
  The test that pinned the two date columns as a known residual is deleted.
  Apart from the one case above, this ports R's behaviour. That case is
  `PARITY.md` row **64**, and Brett ruled on 2026-09-25 that R moves to match
  (hub B-310).

## 0.5.0

**The `0.4.0 → 0.5.0` catch-up window is closed** (roadmap S5; hub queue
**B-126** for the behaviour, **B-153** for the documentation and this number).
It opened on 2026-08-25 when metasalmon released `v0.5.0`, and closing it took
two halves, because the number is a parity claim and metasalmon 0.5.0's own NEWS
entry leads with a documentation claim: that a package reaches
`validate_salmon_datapackage(require_iris=True)` **without opening a single file
in a spreadsheet**. The behavioural half landed first and deliberately left the
number at 0.4.0. Only now is that claim true of this package, so only now may
the number say so.

**The documentation half, in full, because the heading here described the gap
wrongly.** It said `guides/semantic-review.qmd` "still presents the spreadsheet
as the workflow rather than as the fallback". Measured 2026-09-16: the word
*spreadsheet* appeared nowhere in that file, or in any `.qmd` in this repository
— there was no spreadsheet workflow to demote. What the guide did was name
**none** of the nine functions, except one passing mention of
`apply_sdp_semantics()` inside the closure section, and neither accessor as a
call, while `_quarto.yml` had listed all eleven under *Review and edit (in
Python)* since the port landed. The guide is now built around
`create_sdp()` → `review_semantics()` → `accept_suggestion()` /
`reject_suggestion()` → `apply_sdp_semantics()` → `review_metadata()` →
`set_sdp_*()` → strict validation, showing the real printed output of each step,
with the spreadsheet named as the fallback and told why it is one. `index.qmd`,
`README.md` and `guides/parity.qmd` follow.

**`_quarto.yml`'s `quartodoc.version` was a fifth version place nothing
enumerated**, found still reading `0.4.0` while the other four moved. It moves
here, `AGENTS.md`'s list of places grows to five, and three new tests in
`tests/test_public_api.py` pin `uv.lock`, `_quarto.yml` and the guide's coverage
of the review surface against `__version__`, so the next bump cannot miss one
quietly. Two stale prose copies — `index.qmd` and `README.md`, both still
claiming parity with metasalmon **0.1.6** — were deleted rather than updated,
which is the better fix for a copy no test reads.

Tagging `v0.5.0` and publishing the GitHub Release are separate outward acts and
are not part of this change.

### Added

* **`write_sdp_semantic_closure()` produces the reviewed semantic closure**, the
  two files `write_eml_from_sdp()` and `publish_sdp_to_knb()` both require and
  neither wrote. Ports metasalmon backlog **#116** / hub **B-116** (hub queue
  **B-165**); the R half is metasalmon pull request #121. Until now a Python user
  reaching the publication gate had to hand-author
  `metadata/semantic_vocabulary.csv` and `reviewed_semantic_selections.csv`,
  **including a SHA-256 per row and two more in the sidecar**, with the digest
  helper private in `eml.py` and reachable only by importing past the API
  boundary. Neither file was mentioned in any user-facing doc.

  ```python
  closure = write_sdp_semantic_closure(pkg_path, evidence=judgements)
  closure["gaps"]        # term-gap shape, feeds render_ontology_term_request()
  closure["incomplete"]  # found, but short of a required evidence field
  ```

  - **Both canonical sets are derived, neither is reasoned from the other.** The
    measurement set includes a code-resolved `sosa:usedProcedure` and excludes a
    table's `observation_unit_iri`; the review-target set is the reverse. In the
    bundled fixture they differ by exactly one row.
  - **Evidence is resolved through this package's own `find_terms()`**, not a new
    retrieval path, and **no LLM is reachable from it** — pinned by a raising
    binding on the provider call.
  - **Gap, not abort**, the shape Brett ruled on 2026-09-12 for both
    implementations: an IRI every searched source answered about and none has
    becomes a `detect_semantic_term_gaps()`-shaped row and both files are still
    written. **And a gap is a claim, so only that one outcome makes one.** A
    lookup that *did not answer* — a search that raised, or an empty result whose
    `attrs["diagnostics"]` names a failed source — raises `RuntimeError` and
    writes nothing; a term *found* with a blank required field is reported in
    `incomplete` with a warning saying in as many words that it is not an
    ontology gap. Routing either through the gap table would ask an ontology to
    mint a term nobody established was missing.
  - **The degraded-source test is one copy.** `find_terms()`'s own warning and
    this producer both read `term_search._search_failed_sources()`, hoisted out
    of `find_terms()` here. A second copy would let one caller keep manufacturing
    gaps after the other stopped, and nothing in either copy would say which was
    current. `term_requests._namespace_scope()` was hoisted out of
    `render_ontology_term_request()` for the same reason.
  - **The two CSVs and the sidecar install as one link-refusing set**, through
    `sdp_methods._atomic_write_set()`, with both sidecar digests computed over
    the bytes *about to be installed* rather than by hashing files already on
    disk — which is what lets all three join one write set instead of leaving a
    replaced CSV beside its previous `sha256`. The sidecar is edited line-wise
    rather than round-tripped through a YAML dump, because a dump deletes the
    template's own instructions. Root, every intermediate component and each
    final entry are refused when symlinked; **hard links are closed structurally
    by the staged rename rather than detected**, because no portable check can
    see them, and the docstring says so rather than implying coverage.
  - **Verified against R, not asserted.** Both producers driven over the same
    package with the same injected search and the same evidence:
    `semantic_vocabulary.csv`, `reviewed_semantic_selections.csv` and
    `eml-mapping.yml` came out **byte-identical** in the ordinary case, the gap
    case and the incomplete case, and the degraded case aborts in both with the
    same IRI count and the same named source.

  `guides/semantic-review.qmd` gains an *Assemble the reviewed closure* section.
  **That is this item's documentation, not S5's** — the note above about the
  version staying at 0.4.0 still holds, because the guide still presents the
  spreadsheet as the workflow for the review itself (hub **B-153**).

* **The semantic review and the metadata editing no longer have to leave
  Python.** Nine new public functions plus two accessors, porting roadmap
  stream **S5** from metasalmon 0.5.0 (hub queue **B-126**). A salmon data
  package can now be taken from `create_sdp()` to
  `validate_salmon_datapackage(require_iris=True)` **without opening a single
  file in a spreadsheet**, and that whole sequence is asserted end to end in
  `tests/test_sdp_field_setters.py`.

  ```python
  review = review_semantics(pkg_path)
  review                                   # prints each slot and its shortlist
  review = accept_suggestion(review, "spawner_count", "variable", rank=1)
  apply_sdp_semantics(pkg_path, review)
  review_metadata(pkg_path)                # prints the set_sdp_*() call per gap
  set_sdp_dataset(pkg_path, creator="Fisheries and Oceans Canada")
  ```

  - `review_semantics()` builds a re-runnable queue from suggestions that
    already exist, in `review_console.py`. **It never contacts a network or an
    LLM**; a `find_terms` binding that raises is the sentinel that pins this.
  - `accept_suggestion()` / `reject_suggestion()` record a decision and return a
    **new** review, so a whole review is an ordinary re-runnable script.
    `reject_suggestion(reason=...)` records *why* no candidate fitted.
  - `apply_sdp_semantics()` is surgical and re-runnable, in `metadata_write.py`:
    it strips `REVIEW:` from decided fields, clears rejected ones, leaves
    undecided slots untouched, and **does not touch the data CSV bytes**.
    Applying the same review twice produces identical bytes. The metadata CSVs,
    `semantic_suggestions.csv` and the `datapackage.json` field entries are
    installed as **one** transactional set, because per-file atomicity is not
    enough when the rule that would catch a CSV/descriptor drift
    (`datapackage_consistent_with_csv_metadata`) is one of the dead rules in
    `sdp.rules.yaml`.
  - `review_metadata()` and the `set_sdp_dataset()` / `set_sdp_table()` /
    `set_sdp_column()` / `set_sdp_code()` setters, in `sdp_field_setters.py`,
    close what the semantic review structurally cannot see: **a slot with no
    candidates at all**, and free-text `MISSING …:` placeholders. It does not
    read a suggestion list — it reads the package against the rules that decide
    strict validation.
  - `semantic_suggestions()` / `semantic_llm_assessments()` are the supported
    way to read what was previously only reachable through `df.attrs[...]`, and
    `semantic_suggestions(path)` reads `semantic_suggestions.csv` back out of a
    written package, which nothing here did before.

  **The printed call is the contract, not decoration.** The console prints the
  exact call and the user pastes it; there is no prompt loop and no TUI, because
  an interactive prompt would make the decision as unreproducible as the
  spreadsheet it replaces. So the argument set is computed by *resolving* it —
  `table=` and `code_value=` appear only when they are needed to address one
  slot — and the tests `exec()` every printed line and assert it produces the
  decision it claims. A printed call that names a column the package does not
  have passes every substring assertion ever written.

  **The printed call is Python, not R.** R prints
  `review <- accept_suggestion(review, "x", "variable", rank = 1)`; this prints
  `review = accept_suggestion(review, "x", "variable", rank=1)`. Likewise R's
  `NA`-clears-a-field / `NULL`-means-not-passed pair is spelled `pd.NA` and
  `None` here. These are the mirror contract's "simple language differences that
  do not materially change behaviour" and are **not** registered as deviations:
  a Python package that printed R syntax would print a line its own user cannot
  paste, which is the one property the feature exists to have.

* **The SDP schema's `constraints.required` has a consumer.**
  `sdp_schema.sdp_schema_required_field_names()`,
  `sdp_schema_fields()` and `sdp_schema_field_description()`. The Frictionless
  metadata schemas have carried the constraint since the schema bundle landed
  and **nothing in this package read it**, so a field the spec calls required
  and one it calls optional were indistinguishable here and the only
  requirement checks were the hand-enumerated ones in `package_io`.
  `review_metadata()` is built on it.

* **The three descriptor builders are extracted and shared.**
  `package_io._descriptor_field_entry()`,
  `_descriptor_apply_resource_meta()` and `_descriptor_apply_dataset_meta()`
  were inline in `write_salmon_datapackage()`; the setters and the review
  write-back now call the same three, so "the surgical patch produces the shape
  a rebuild would" is true by construction rather than by a test that has to
  imagine every field. Measured anyway, over seven field/setter combinations,
  by `test_a_setter_patch_produces_the_descriptor_a_rebuild_would`. No
  descriptor bytes changed: the existing byte-level descriptor tests are
  unchanged and green.

* **The existing-empty-directory write is finally pinned.** This package has
  always written into an existing directory that contains nothing without
  `overwrite=True`, and **had no test for it** — which is half of why PARITY.md
  row 54 survived from before the 0.1.6 parity claim through four minor
  versions of green suites. `tests/test_current_workflow.py` now pins the write
  itself, the `create_sdp()` path, and a parametrized trio of near misses: a
  dot-file, a stale ownership sentinel, and an empty `data/` subdirectory each
  make the directory **non-empty** and still require `overwrite=True`.
  Emptiness is never recursive.

  Brett ruled on 2026-08-24 ("Go with the python implementation"), so **this
  package's behaviour is unchanged and metasalmon moved** to match it. Row 54
  is retired as converged in both registers. `write_salmon_datapackage()`'s
  docstring and `guides/faq.qmd` now state the rule instead of leaving it
  implicit.

### Fixed

* **An enumerable string column is typed `categorical`, not `attribute`.**
  Ported from metasalmon pull request #112 (backlog **#95**), ruled **Q29** on
  2026-09-05; hub queue item **B-125**. R-shipped-first lag, so it opens no
  `PARITY.md` row.

  A column that has a code list is categorical by the specification's own
  definition. `infer_codes_from_resources()` seeds one `codes.csv` row per
  distinct value of an enumerable string column, and the specification's
  `codes_required_for_categorical_columns` rule binds a code list to
  `column_role = "categorical"` — so `create_sdp()` was writing a dictionary
  row and code rows that contradicted each other in a single call, and
  `scripts/validate_package.py` in `smn-data-pkg` rejects every such row as
  "targets a non-categorical or unknown column". Measured on the bundled 30-row
  example: **twelve** columns were typed `attribute` while carrying seeded code
  rows — `AREA`, `POPULATION`, `SPECIES`, `RUN_TYPE`, `WATERBODY`,
  `WATERSHED_CDE`, `RELIABILITY`, `FULL_CU_IN`, `ENUMERATION_METHODS`,
  `ESTIMATE_METHOD`, `ESTIMATE_CLASSIFICATION`, `ESTIMATE_STAGE` — and now none
  is.

  The correction is in role inference with the seeder downstream of it, per the
  ruling, and the two now read **one** predicate:
  `metadata.values_form_code_list()`, built on `metadata.code_list_values()`,
  which *is* the seeder's criterion (a string or categorical column with 1 to
  `CODE_LIST_LIMIT` distinct non-missing values). Three branches of
  `infer_column_role()` answered `attribute` and now consult it — the
  identifier-qualifier branch, the method-token branch and the final default.
  The identifier, temporal and measurement checks deliberately still run first,
  so a key, a date, or a unit-bearing or percent-like text column keeps its role
  even when its values happen to repeat.

  A method-named column whose values enumerate (`ESTIMATE_METHOD`,
  `ENUMERATION_METHODS`) is a code list too, and its procedures resolve through
  `codes.csv$term_iri`; a free-text method note stays an attribute.

  Eleven rows of the `EraColumnRoleTests` differential fixture move with this.
  **Each moved in R first**: R and Python were run over the same thirty-one
  name/value pairs and agree on every row, so no expectation was edited to fit
  the Python change.

* **A reviewed semantic decision is no longer overruled by the unattended
  auto-apply heuristic.** `apply_semantic_suggestions(strategy="reviewed")` ran
  every accepted row through `_filter_auto_apply_suggestions()` at
  `semantics.py:1294` — the lexical compatibility gate that decides whether a
  *seeded* top-1 hit is safe to write into a dictionary nobody has looked at. On
  the reviewed path a human has read the definition and said yes, so the effect
  was that a regex silently overruled the decision and the caller was told only
  that some rows "did not meet the requested filters". The unattended `"top"`
  and `"llm"` paths keep the gate, which is the whole reason the gate exists.
  metasalmon backlog **#118**, which this package carried in the same shape.

  Reproduced before the fix and pinned after it by
  `ReviewedExemptFromAutoApplyGateTests`, whose fixture is the shape the defect
  actually takes: an `attribute` column whose accepted term label shares no
  token with the column name. Before: `term_iri` stayed blank. After: the
  accepted IRI is written, and `"top"` still drops it.

* **A review decision now survives being put down and picked up again.**
  `semantic_suggestions.csv` gains a **`decision_reason`** column, and
  `review_semantics()` replays the recorded `decision` on queue rebuild. Until
  now nothing read the `decision` column back: a reject *clears* the field, a
  cleared field reads as undecided, and so a reviewer who worked through
  sixteen slots, rejected four and came back the next day was asked the same
  four questions with no sign they had ever answered them. Decided slots are now
  kept out of the default queue and shown under `include_filled=True`.
  `review_metadata()` reads the reason back onto the gap the rejection left —
  otherwise that gap comes back looking exactly like one nobody ever considered.
  Applying a review also **preserves** decisions it does not itself carry, so
  Monday's four rejections are not erased by Tuesday's acceptance.

* **`review_metadata()` no longer reports a clean package that strict
  validation refuses.** An unresolved `REVIEW:` IRI is non-blank and is not one
  of the three `MISSING …` / `REVIEW REQUIRED:` prose spellings, so the gap scan
  passed straight over it while `_collect_review_iri_issues()` refused the
  package for it. The visible failure was `review_metadata()` printing "No
  outstanding metadata." for a package
  `validate_salmon_datapackage(path, require_iris=True)` then rejected — which
  breaks the one handoff the scan exists to provide, and is the state a user
  reaches by leaving any part of the semantic queue undecided. Every
  schema-declared `*_iri` field of `tables.csv`, `column_dictionary.csv` and
  `codes.csv` still carrying a marker is now reported, with the draft value shown
  and the console footer pointing at `review_semantics()`, which has the
  candidates. Such a slot now appears in **both** reviews; a duplicate report is
  the right answer where reporting it in neither was the defect.

  **Which files, exactly, is a measurement and not a reading** — the three gates
  that sweep the marker do not sweep the same files, so no single call site shows
  the answer. Measured 2026-09-16, one marked field per file:
  `validate_salmon_datapackage(require_iris=True)` refuses `tables.csv` and
  `column_dictionary.csv` and **passes** `codes.csv` and `dataset.csv`; the EDH
  XML gate refuses all three of the first but not `dataset.csv`. `codes.csv` is
  therefore reported although that validator does not refuse it, because
  `create_sdp()` tells the user every `REVIEW:` entry must be confirmed, the EDH
  gate refuses one and `read_salmon_datapackage()` warns about one — a scan that
  stayed silent would be the only voice in the package saying the marker is
  fine. `dataset.csv` is excluded because no gate refuses one there at all.
  `test_which_files_a_review_marker_actually_blocks` asserts all twelve
  file/gate answers, so a gate that changes which files it sweeps fails a test
  instead of drifting. That the validator passes a `codes.csv` marker at all is a
  defect in the **validator** and the same in metasalmon — `AGENTS.md` says
  strict validation fails if any `REVIEW:` marker remains — reported rather than
  fixed under this item.

  **Known gap, pinned rather than closed.** The scan reaches only the
  *schema-declared* fields, because every row it reports must print a runnable
  `set_sdp_*()` call and `_set_sdp_metadata()` refuses an undeclared field. An
  `*_iri` column hand-added to `tables.csv` is swept by
  `_collect_review_iri_issues()` and not by the scan, so that one case still
  reaches "No outstanding metadata." plus a refusing validator.
  `test_an_undeclared_iri_column_is_still_missed` asserts it, with its retirement
  condition in the docstring; no code path in this package writes such a column,
  so it is reachable only by hand-editing.

  `is_review_placeholder()` was **not** widened. It mirrors R's
  `.ms_is_review_placeholder()` and its narrowness is load-bearing for five other
  callers — the `license` gate reads it precisely *because* a bare `REVIEW:` IRI
  is not prose, and the placeholder sweep in `validate_salmon_datapackage()`
  excludes the marker because it has its own reporting path. The IRI-field test is
  a second predicate, `_is_unresolved_iri()`, and a test pins that the prose one
  still answers `False` for a `REVIEW:` IRI.

* **`review_metadata()` keeps its documented no-network promise.** The scan is
  built on the schema's `constraints.required`, and it read the schema through
  `load_sdp_schema()`, whose default `"auto"` source fetches six documents over
  HTTP before falling back to the copy bundled with the package. So on a fresh
  process a function documented as never contacting a network contacted one, and
  waited out a timeout per document when there was none. `sdp_schema_fields()`,
  `sdp_schema_field_names()`, `sdp_schema_required_field_names()` and
  `sdp_schema_field_description()` gain a `source` argument, and
  `sdp_field_setters` passes `source="vendored"` throughout — the setters too,
  because a call `review_metadata()` prints must be one `_set_sdp_metadata()`
  accepts, and it would not be if one read the remote schema and the other the
  bundled one. The vendored read goes straight to the bundled document rather
  than through `load_sdp_schema(source="vendored")`, whose cache is a single slot
  keyed by source: alternating sources in one process would evict the bundle each
  time and make the *next* `"auto"` read re-fetch.

  Proved with a sentinel rather than by reading, the way the R side proves LLM
  opt-in: an injected `requests.get` that raises. It derives from `BaseException`
  on purpose, because `load_sdp_schema()` catches `Exception` and falls back, so
  an ordinary raising stub would be swallowed and the test would pass either way.
  The test also un-pins `tests/conftest.py`'s suite-wide
  `sdp_schema_source="vendored"` and clears the caches — that pin is why nothing
  caught this, and it is a fact about the test environment rather than evidence
  about the default.

  A second guard, `test_the_offline_path_opens_no_socket_at_all`, blocks
  `socket.connect` / `connect_ex` / `create_connection` instead of `requests.get`
  and covers the console renderer and the four setters as well as the scan.
  Injecting `requests.get` guards the call the fetch makes *today*: a move to
  `requests.Session`, `urllib`, `httpx` or a subprocess would leave that sentinel
  green while every call reached the network. Both guards were demonstrated
  failing against the pre-fix tree, which is the only thing that distinguishes a
  guard from a comment.

* **A hand-picked accept now reaches the decision record.**
  `accept_suggestion(..., iri="...")` is the supported escape hatch for a term
  retrieval never surfaced, and a shortlist match was the only way an `accepted`
  row was ever written to `semantic_suggestions.csv`. So a hand-picked IRI left
  the mask empty: every candidate was marked `not_selected`, nothing was marked
  `accepted`, and the acceptance survived only in the user's script while the
  metadata CSV had it — the one decision the documented evidence trail lost, and
  the one `review_semantics(include_filled=True)` could not replay. The accepted
  IRI now gets its own row, carrying the slot's addressing columns and
  `source="user"`, rather than an existing candidate being relabelled: the
  shortlist rows are accurate as they stand — none of them was selected — and the
  thing with no row is the term the user supplied.

  The row is inserted at the **head** of its slot, not appended to the file.
  `review_semantics()` derives `rank` from file position and then drops everything
  past `max_candidates` (5 by default), so an appended record would rank 6 behind
  a full shortlist and be filtered straight back out — the same decision lost one
  layer further on. At the head it ranks 1, which is also what makes a replayed
  `accept_suggestion(..., rank=1)` re-accept the term that was actually chosen.
  Re-applying is still byte-identical: the second pass finds the row the first
  recorded and matches it.

  **All three of the fixes above are owed in metasalmon, and none of them is a
  `PARITY.md` row.** Each was measured against metasalmon 0.5.0 and found in the
  same shape, so they are ports rather than deliberate differences and the
  register would be the wrong place for them (hub queue **B-126** says so
  explicitly). Measured 2026-09-15 against metasalmon 0.5.0 under R 4.3.3:
  `.ms_is_unfilled_metadata()` (`R/sdp-field-setters.R`) answers `FALSE` for
  `REVIEW:https://…`, and R's `review_metadata()` prints "No outstanding
  metadata." for a package `validate_salmon_datapackage(require_iris = TRUE)`
  refuses; R's `review_metadata()` reaches `httr2::req_perform` on the default
  `metasalmon.sdp_schema_source` through `.ms_metadata_schema_fields()` →
  `.ms_load_sdp_schema(quiet = TRUE)`; and R's `apply_sdp_semantics()` writes the
  hand-picked IRI into `column_dictionary.csv` while leaving
  `semantic_suggestions.csv` with a lone `not_selected` row and replaying zero
  decisions on rebuild (`R/metadata-write.R`, the `accepted <- in_slot & …` mask).
  Until the R half lands, these three are temporary divergences that go the
  direction the mirror contract's "the mirror is not automatically the follower"
  clause allows: Python got it right here, and R changes.

* **An empty queue under a bad `columns` filter no longer reads as success.**
  `review_semantics(pkg, columns=["TYPO"])` would have reported an empty queue,
  telling a user who mistyped a column name that their package was finished. A
  `columns` value matching no column is an error that names the columns that do
  exist.

* **`prune=True` warns before it destroys recorded review decisions.** Pruning
  wipes the package directory, and `semantic_suggestions.csv` is not among the
  files a rewrite produces, so a user reaching for `prune` mid-review silently
  lost the audit trail. The prune still happens — a clean rebuild is a
  legitimate thing to want — but it now says what it is about to take, and only
  when there is a recorded decision to lose. *Retires when* the write path
  preserves `semantic_suggestions.csv` across a prune.

### Changed

* **The review checklist stops sending users to a spreadsheet.**
  `README-review.txt`, which `create_sdp()` writes into every package, told
  users to review the CSVs; it now hands over the Python calls in order, each of
  which prints the call for the next step. The spreadsheet path is still
  supported and still described — as the fallback, with the reason it is the
  fallback: a spreadsheet edit leaves no record of *why* a value was chosen.

* **`PARITY.md` row 31's final clause is amended in place**, not appended to. It
  closed with "verified identical to R's output for all three strategies", which
  was true when written and went false at metasalmon 0.5.0. It now records that
  the identity was broken at 0.5.0 and holds again as of this port,
  **re-measured** against metasalmon `main` @ `4cd085c` (`DESCRIPTION` 0.5.0):
  the three strategies over the `expected-apply-strategies.json` frame plus the
  #118 case under `reviewed` and `top` — five values, byte-identical in both
  implementations. A new row saying the two differ, sitting under an older row
  saying they were verified identical, would leave a reader to guess which
  sentence is current.

* **The `_quarto.yml` API reference gains a "Review and edit (in Python)"
  group** for the nine functions and the two accessors.

* **`create_sdp()`'s deterministic prefill now applies every role the evidence
  allows, and marks all of it.** `_auto_apply_package_suggestions()` passed
  `roles=["variable", "property", "entity", "unit"]` on both of its paths; it
  now passes `roles=None` on the deterministic (`"top"`) path, so
  `constraint_iri` and `statistical_modifier_iri` fill when — and only when —
  the column's own name, label or description carries the evidence for the
  qualifier or the aggregation. The gates that decide this
  (`semantics._measurement_suggestion_is_compatible()`) already existed and
  were already faithful mirrors of metasalmon's; the role filter sat in front
  of them and meant they never ran for these two slots.

  **Both new slots are marked `REVIEW:` like the four core ones**, and that is
  not a detail of the port. Review-visibility is the property Brett's ruling
  turned on — an unmarked constraint IRI is an unreviewed assertion in a slot
  the user never asked about — so a port that filled the same slots without
  marking them would have taken the behaviour and dropped its justification.

  Adopts metasalmon's behaviour on Brett's ruling of 2026-08-24 ("Yeah lets go
  the R way"), retiring PARITY.md row 57. **Two things the port found that the
  row did not describe.** First, metasalmon's "no role restriction" is true of
  its **deterministic path only**: its LLM path restricts to the same four core
  roles, so porting `roles=None` unconditionally would have widened this
  package *past* metasalmon and re-opened the divergence in the other
  direction. The split is now mirrored and pinned by
  `test_llm_auto_apply_still_refuses_the_two_qualifier_roles`. Second,
  **neither side pinned the positive case** — both suites asserted the slots
  stay empty when the gate rejects and neither asserted they ever fill, which
  is precisely how the divergence survived two green suites.

  `guides/faq.qmd`, `guides/semantic-review.qmd` and `guides/parity.qmd` all
  carried the "never auto-filled" claim, which was true of this package and
  false of metasalmon. All three are corrected in the same change, and each
  says so rather than quietly reading correctly.

### Registered

* **PARITY.md row 60** — `create_sdp()` refuses a doomed write *after* running
  inference here and *before* it in metasalmon. Measured, not read: a
  `create_sdp()` into an existing non-empty directory with `overwrite=False`
  runs `infer_salmon_datapackage_artifacts()` once here and zero times there.
  The outcome is identical on both sides, so no assertion about the result
  could ever have seen it; what differs is wasted work, and with
  `llm_assess=True` that work is billable. Found while implementing the row 54
  ruling and deliberately **not** fixed — direction is a ruling, not a
  drive-by. Raised as hub Q17.

* **PARITY.md row 61** — the `REVIEW:` marker is written without a trailing
  space here and with one in metasalmon. Every detector on both sides matches
  the no-space prefix, so each recognises the other and strict validation
  refuses both; the difference is inert to behaviour and visible only in bytes.
  Found by the row 57 differential, and it is invisible to every test either
  side has, because both build the expected string from their own prefix.
  Registered rather than converged: Brett was asked which slots a prefill may
  fill, not what the marker's bytes should be. Raised as hub Q18.

## 0.4.0

**The bump the S10 chunks were saving.** This release closes the
`0.2.2 → 0.4.0` catch-up window against metasalmon **v0.4.0**
(`4e2bbb6c2a7cc578cb05f9f350c834c89796142c`, verified against a pristine
`git archive` of that tag, never a working checkout).

The version number is a parity claim, so it is worth saying exactly what it now
claims and on what evidence. Every entry in metasalmon 0.4.0's `NEWS.md` was
audited against this tree before anything was written: 25 entries, each
resolved to present / absent / registered / not-applicable with the file and
line that proves it. The S10 chunks (A–H, merged 2026-08-22) had made this
package behaviourally complete through metasalmon **0.3.0** — but 0.4.0 is
0.3.0 *plus* the post-0.3.0 fix stream, and its headline feature landed in R
**after** every chunk was written. Bumping without porting it would have made
the claim false, which is the exact condition the release was cut to end.

Four gaps were found and ported; five differences were registered instead,
each with the condition that would retire it.

### New

* **`publish_sdp_to_knb()` and `write_eml_from_sdp()` take a
  `knb_environment`, so a deposit can finally be rehearsed** (roadmap S3, the
  mirror of metasalmon 0.4.0's headline). The member node, coordinating node,
  resolver, and Solr endpoints were module-level constants in
  `knb_publication.py` pinned to production — this is the first state those
  modules have ever had to vary. Two environments, matched exactly, with no
  partial matching, no custom endpoints, and no fallback between them:

  | Environment | DataONE network | Member node | Credential |
  |---|---|---|---|
  | `"test"` | `STAGING` | `urn:node:mnTestKNB` at `dev.nceas.ucsb.edu` | `set_dataone_test_token()` |
  | `"production"` | `PROD` | `urn:node:KNB` at `knb.ecoinformatics.org` | `set_dataone_token()` |

  Every value comes from the DataONE node documents themselves, read on
  2026-08-22 for the R implementation and mirrored here unchanged.

  **A dry run defaults to `"test"`; a live call has no default.** That is
  Brett's 2026-08-22 ruling — develop against the test node first, post to
  production once the package looks good there — and an unstated environment on
  a live call raises rather than silently targeting production. Live
  publication still demands `confirm=True` in both environments; naming an
  environment is not a substitute for approving the plan, and a rehearsal does
  not relax the gate.

  Three properties are structural rather than advisory, and each is
  revert-verified — the port was mutated four ways and each mutation was
  confirmed to fail the test that covers it:

  - **An environment switches whole.** Every derived URL is built in
    `knb_environments.py` from that environment's own member-node and
    coordinating-node base URLs, so no assignment in the package can pair a
    test node with a production Solr endpoint. Reads re-derive the whole record
    from the plan's fingerprinted `node_id` and refuse any plan whose network,
    node, and environment name disagree — a hand-edited manifest cannot smuggle
    a mixed pair through, and neither can the default REST adapter, which now
    refuses a mismatched network/node pair and any unregistered node.
  - **A test deposit cannot mint production identity.** The node identifier in
    every SystemMetadata and OAI-ORE artifact is the selected environment's
    own, and identifiers are scoped through `pid_preimage()` so a test PID can
    never collide with or be mistaken for a production one. The SDP archive is
    the sharpest case: its bytes are environment-independent, so without the
    scope the same package would mint the same archive identifier in both.
  - **The reviewed production EML is never replaced.** A test document has
    different bytes, so test artifacts go to `publication/test/` while
    production keeps `metadata/eml.xml` and `publication/knb-manifest.json`. A
    rehearsal is publication-writer output that the base package writer
    preserves, which is asserted by hashing the rehearsal before and after an
    ordinary `write_salmon_datapackage()` rewrite.

  Test deposits also request zero replicas, and a revision may not cross
  environments. **Production behaviour is unchanged**, and that is pinned
  rather than asserted: production identifier preimages are byte-identical to
  those minted before this change, verified against R's own v0.1.8 manifest
  fixture — every metadata and data PID, the package id and the series id.
  `publish_sdp_to_knb()` and `write_eml_from_sdp()` now also return the
  resolved `knb_environment`.

  A test plan's manifest carries `knb_environment` immediately after `node_id`,
  where R puts it. It is deliberately **not** fingerprinted, so every manifest
  written before this field still validates; and a plan that has no
  `knb_environment` omits the key rather than writing a null, mirroring R's
  list semantics exactly, so era manifests stay byte-identical on both sides.

  No live deposit has been performed in either environment; a test-node token
  is still outstanding.

### Fixed

* **`statistical_modifier` reached ranking with no source preference at all.**
  The seventh surface of the role contract, missing on *both* sides: the role
  has had `ontology-preferences.csv` rows since sdp-0.3.0 and
  `sources_for_role()` serves it from `smn` and `ols`, but `role_boost` had no
  entry, so it was scored on base weight alone — a 0.1-0.2 spread across
  sources, which is no source preference at all. It now carries
  `smn = 1.5, ols = 0.4`. Measured: the smn-over-ols margin on two otherwise
  identical candidates moves from **1.9 to 3.0** (`constraint`, the closest
  comparable role, is 3.8).

  **The guard that would have caught it is now able to.** `role_boost` and
  `base_source_weight` were dict literals inside `_score_and_rank_terms`, with
  nothing enumerable to assert against, and
  `tests/test_role_contract_guard.py` said so — it covered six of seven
  surfaces and named the seventh as out of reach. They are module constants
  now (`term_search.ROLE_BOOST`, `.BASE_SOURCE_WEIGHT`), and that guard checks
  what R's `test-smn-outranks-gcdfo.R` checks: every role with ranking
  preferences has a boost entry, and `smn` leads `gcdfo` wherever both are
  ranked. A second test pins the constants to the scorer that reads them, so
  hoisting them cannot drift into a second copy. This does not deliver a
  ranking-*profile* system (hub backlog #87); that tripwire stays.

* **The accepted manifest-writer set has one owner.** `provenance.py` now owns
  the pair of writer strings every manifest validator accepts, and
  `sssom.py`, `measurement_decompositions.py` and `reproducibility.py` resolve
  through it instead of each re-typing the pair. Re-typing is how the
  honest-provenance ruling got applied twice out of three times on the R side,
  leaving `validate_sdp_reproducibility_manifest()` rejecting Python-written
  manifests — and blocking KNB publication of any Python-written SDP, since
  publication validates the manifest while planning. A structural guard
  (`tests/test_provenance.py`) fails if any validator re-types a writer
  literal, reading the function body with the docstring stripped so a
  validator that merely *documents* its accepted writers still passes.

* **A reproducibility-manifest version that is not a string is refused.**
  `_validate_manifest` coerced the value with `str()`, so a JSON number,
  boolean or array passed as a version and the manifest claimed a version it
  did not have. metasalmon 0.4.0's NEWS says "both Python readers already"
  rejected those; that was true of `measurement_decompositions.py` and not of
  this one. Both now demand one non-blank string, through the shared
  `provenance.version_ok()`. The SSSOM validator deliberately keeps its weaker
  presence-only check, because metasalmon's asks the same weaker question and
  the two readers of one artifact must accept the same manifests.

* **A whitespace-only metadata scalar is absent from the descriptor, as it is
  in R.** Every scalar presence test in the descriptor builder now goes through
  `package_io._meta_scalar_present()`, which renders the value to text and
  **trims** it before deciding — the mirror of `.ms_meta_scalar_present()`.
  `_has_value` did neither, so a whitespace-only `primary_key` passed the
  presence test, split to nothing, and wrote `"primaryKey": []` into
  `datapackage.json` — a key R cannot produce and the SDP publication
  validator has no reading for. A whitespace-only scalar now produces a
  descriptor byte-identical to an empty one.

### Documentation

* **Docs that were wrong, not merely absent, are corrected.**
  `guides/semantic-review.qmd`, `guides/glossary.qmd`, `README.md` and
  `guides/parity.qmd` all still described a dictionary **method** slot that
  sdp-0.3.0 removed; the glossary named four I-ADOPT components instead of
  five. `guides/parity.qmd` was the worst of it — it claimed 0.1.6 parity
  against a 0.2.1 package and listed EML export, KNB publication, SSSOM,
  measurement decompositions and observation structures under "Not yet in
  Python", every one of which ships. Its "not yet" list now names what is
  actually missing, each item pointing at its `PARITY.md` row. The checked-in
  generated `reference/*.qmd` remain stale (regenerating them needs quartodoc
  and a `quarto` binary); the source docstrings they were generated from were
  already correct.

### Registered rather than ported

Five differences are recorded in [PARITY.md](PARITY.md) with retirement
conditions instead of being changed here, and rows 11, 12, 16, 28, 29 and 32
were updated where 0.4.0 moved what they describe:

* **Row 54** — `write_salmon_datapackage()` accepts an existing *empty*
  directory without `overwrite=True`; metasalmon refuses it. Pre-0.1.6 debt,
  carried forward silently since `e33526d`, pinned by neither side's tests. No
  0.4.0 entry calls for a change and which order is right is a ruling.
* **Row 55** — the datetime-observation-dimension defect this package fixed on
  2026-08-17, seven days before metasalmon released the same fix, having
  deliberately mirrored the rejection before that. The window in which the two
  sides knowingly differed had no register row at all.
* **Row 56** — a `POSIXct`/`Timestamp` metadata scalar renders differently in
  the descriptor and in the CSV, on both sides, in opposite directions. A
  unilateral change would match neither R's output nor this package's own CSV;
  the canonical lexical form for a metadata instant is a profile decision
  (hub backlog #93).
* **Row 57** — `create_sdp()`'s deterministic prefill is narrower here
  (`variable`, `property`, `entity`, `unit`); metasalmon 0.4.0 also applies a
  constraint or statistical modifier when the column text carries the
  evidence. Each side's prose matched its own code while the code diverged.
* **Row 58** — no counterparts to metasalmon 0.4.0's two new vignettes. A
  prose gap, not a capability gap.

Rows 54-58 are **one-sided** until the hub lands its twins; the register says
so in as many words, and `check-parity-registers.py` reports them.

### Verified, not assumed

* Both dependency legs, import-probe confirmed against the tree under test:
  **795 passed / 3 skipped** with `[test,eml,context]`, **682 / 116** with core
  dependencies only, with the core leg asserted to have no extra importable.
* Every fix above is revert-verified: the fix was undone and the covering test
  confirmed to fail, then restored.
* Production KNB output is pinned against R's own v0.1.8 manifest fixture, so
  "production is unchanged" is a cross-implementation measurement rather than
  an assertion about this package alone.

---

The S10 chunk work below shipped under `## Unreleased` and is part of this
release. It was left unversioned deliberately: the chunks delivered behaviour
verified against metasalmon's post-0.3.0 `main`, which no R release contained,
and nobody had ruled what a number could claim about that. metasalmon v0.4.0 is
that ruling.

### S10 chunk H — the abort-safe write path

`write_salmon_datapackage()` is now **transactional over the files it owns**.
The mirror of metasalmon PR #77 (hub backlog #96's ordering half), and the
defect it fixes was measured present here before the fix, not inherited on
faith.

- **An abort no longer destroys the caller's package.** The old path called
  `_prepare_package_dir()` first — unlinking every managed path, or
  `shutil.rmtree`-wiping the directory under `prune` — and only afterwards
  rendered resources, loaded the SDP schema, built the descriptor and wrote
  the metadata CSVs. Every one of those is an abort point, and an exception
  in that window left the package with its data CSVs and **nothing else**:
  `datapackage.json`, all of `metadata/`, and the ownership sentinel deleted
  with no replacement. Measured against the pre-fix code, an injected abort
  during the descriptor build reduced a valid package to a single
  `data/obs.csv`.
- **Render first, install atomically, clean up last.** The complete write set
  — data resources, metadata CSVs, `datapackage.json`, sentinel — is rendered
  to bytes before anything on disk is touched, then installed by
  `_commit_package_write()`, the single destructive step. Installation goes
  through `sdp_methods._atomic_write_set()`, the existing rollback-capable
  writer this package already mirrors from R, rather than a second one:
  same-directory staged siblings, originals renamed aside, rollback on any
  mid-install failure, umask-default modes. Stale managed paths this call did
  not rewrite are unlinked only **after** the install succeeds.
  `_prepare_package_dir()` is replaced by `_check_package_write_dir()`, which
  performs no deletion at all.
- **`prune=True` is honestly narrower rather than silently equal.** The wipe
  removes files this writer does not own, so those sidecars are not in the
  write set and nothing can restore them. The wipe now runs as late as
  possible — after every input-dependent computation and the full byte
  rendering have succeeded, so an input-triggered abort leaves the package and
  its sidecars intact — but a *pure filesystem* failure between the wipe and
  the install remains unrecoverable. Stated in the code and in the function's
  own docstring instead of being papered over. The symlink containment guard
  now also covers the prune wipe, which previously relied on the earlier
  metadata-subset check alone.
- **The bytes did not change.** The reorder is byte-neutral by construction —
  each file is rendered through its exact former writer call, deliberately not
  through a shared JSON or CSV helper that differs in separators or
  terminators. Verified rather than asserted: five packages (the shipped
  30-row example, an R-written fixture round-tripped, an in-place rewrite, a
  `prune=True` rewrite, and a no-codes/no-descriptor package) hash identically
  file-for-file before and after, and the example package remains
  byte-identical to metasalmon `main` @ `3b620ae` on all six shared files.
  Two guard tests pin the in-memory renders against direct `to_csv` and
  `json.dump` writes so a future pandas or stdlib change cannot drift them.
- **A structural guard, with a stated retirement condition.**
  `tests/test_write_datapackage_abort_safety.py` fails if the writer body
  regains a direct filesystem call, which is what would reopen the window
  while every trigger-specific test stayed green. It says what it covers and
  what would retire it; its scan surface differs from R's twin
  (PARITY.md row 52).
- `create_sdp()` writes the package through the same helper, so it inherits
  the fix; a regression test pins that. Its three **create-owned sidecars**
  (`README-review.txt`, `semantic_suggestions.csv`,
  `metadata/metadata-edh-hnap.xml`) are still unlink-then-rewrite — hub
  backlog #111's shape, measured present here and, for the EDH XML, on a
  *wider* window than R's. Registered as PARITY.md row 53, not fixed here.

### S10 chunk F — redaction

metasalmon 0.2.5's redaction contract, verified by driving both redactors
over a 31-string adversarial battery (credential headers, cookie jars,
serialized JSON credentials, qualified tokens, token-count diagnostics, JWTs,
provider keys, URLs with query-string keys, multi-line splits): **byte-identical
to `.ms_redact_secrets()` on metasalmon `main` @ `794647a`** after this chunk,
against three divergences before it.

- **Credential redaction covers qualified token names.** `_CREDENTIAL_NAME`
  enumerated `dataone[_-]?token`, so the production credential was redacted
  and `dataone_test_token` / `knb_staging_token` were not — the worst
  possible split, since staging is the credential a first-time user is most
  likely to paste into a script, and it leaked *at rest*: captured provider
  errors are stored on returned frames and written to CSV. The rule is now
  structural — any qualified name whose final segment is `token` — so a
  credential introduced later is covered without another patch. `token` must
  be the final segment, so `max_token_count` and `total_tokens` survive in
  provider diagnostics, and a name continuing past `token`
  (`dataone_token_v2`) is deliberately unmatched, matching R's recorded
  trade — that last verdict *changed* here, from redacted to left alone.
  The separator's whitespace class was also aligned to R's PCRE
  `[[:space:]]`, so a name split from its value by a newline redacts
  identically on both sides.
- **The second redaction implementation is deleted.**
  `knb_publication._redact` (mirror of the `.ms_knb_redact()` R 0.2.5
  deleted) and `text_safety.redact_secrets()` were two implementations of
  one security contract, and only one gets extended when a pattern changes —
  exactly how the gap above arose in R. KNB boundary messages (`_abort_safe`,
  the live-adapter warning wrapper, the DataONE REST error) now redact
  through the shared function, which is strictly stronger: it also catches
  `x-api-key`, provider API keys, and serialized JSON credential forms the
  deleted version missed. One observable output changed with the
  consolidation, exactly as it did in R at 0.2.5: a `Authorization: Bearer …`
  line is now redacted as a credential header (whole line), not just its
  Bearer payload. `tests/test_text_safety.py::test_exactly_one_redactor_exists`
  is the standing guard, and PARITY.md row 37's redaction half retires as
  converged. The era `expected.json` fixture's three `redact_*` helper
  values retire with the function they pinned.
- The capture-time URL-redaction sites chunk E placed in `_safe_json`
  inherit the structural rule automatically — the one-redactor property is
  what makes that sentence true, which is why 0.2.3's URL rule and this
  consolidation were scoped together.

### S10 chunk E — cache, environment and network robustness

metasalmon 0.2.2's and 0.2.3's cache/environment/network behaviours, verified
by **running both implementations over the same inputs** against metasalmon
`main` at `794647a` (2026-08-22; the R tree carrying every post-0.3.0 fix —
same convention as chunks A–C, execplan open decision 2 / hub Q7 pending):

- **The smn/gcdfo term indexes are resolved once per session** (0.2.2).
  `_smn_term_index()`/`_gcdfo_term_index()` had no cache at all, so every
  `find_terms()` call re-fetched and re-parsed both ontologies — the same
  cost R paid when its stamp check sat after the fetch. `refresh=True`
  bypasses and replaces the cache; a failed resolve caches nothing. The
  trade mirrors R's: a module updated upstream mid-session is not picked up
  until `refresh=True`, the stronger guarantee for seeding.
- **Environment switches are read at call time, under the package's own
  name.** `SALMONPY_CACHE` was read at import — the exact bug class R 0.2.2
  fixed for `METASALMON_CACHE`, where an installed package captured the
  importing process's environment once and the cache could never be enabled
  afterwards. The switch is now the call-time `METASALMONPY_CACHE`
  (truthiness verified value-for-value against R), and the stale `SALMONPY_`
  prefix is renamed to `METASALMONPY_` across the package
  (`METASALMONPY_DEBUG_FETCH`; test-only Qualark gates renamed cleanly).
  **Deprecation window, decided here:** the old `SALMONPY_*` spellings keep
  working with a once-per-process `DeprecationWarning` and are removed in
  the **first tagged release after the S10 parity release** (PARITY.md row
  50 carries the decision and its retirement condition).
- **A failed vocabulary lookup is no longer indistinguishable from a
  successful empty one** (0.2.2). `_safe_json` returned `None` for both, so
  a degraded OLS looked exactly like "no such term exists" — the input that
  drives `request_new_term` escalation, letting an outage manufacture
  ontology gaps. Failures are now signalled per source and recorded in the
  diagnostics frame as `status="http_error"` (columns now match R's,
  including `elapsed_secs`; a source returning rows past a failed side
  request is a partial answer, not a clean success), surfaced as a warning,
  and **a degraded lookup is never written to the result cache**. The curl
  fallback gained `--fail` so an HTTP error page served as valid JSON cannot
  masquerade as a successful lookup.
- **`publish_sdp_to_knb()` gains `overwrite`** (0.2.3). A dry run could not
  be re-planned after correcting an input: the SDP archive writer, the
  plan-mismatch check, and the resource-map ownership check each treated an
  existing artifact as a published one, and none of the messages said the
  way forward. `overwrite=True` rebuilds derived artifacts and replaces a
  manifest and resource map left by an *unpublished dry run*; eligibility is
  decided before the plan builder mutates anything, a manifest whose status
  is not `dry_run` still requires a reviewed revision, and live publication
  is still gated by `confirm`. Differential: the full corrected-input
  sequence over the same package matches R gate-for-gate, with byte-exact
  `package_id`/`series_id` across implementations.
- **The default LLM providers now retry** (0.2.3). There was no retry at all
  — a 429 or a 503 failed the whole review on the first try, after the user
  had already paid for every preceding request. All three provider call
  sites (generic, bundle, exploration; chat-decomposition stays direct,
  matching R) route through `_request_json_with_retries`: 3 total attempts
  (4 for openrouter `:free` and chapi `gpt-oss*`, matching
  `.ms_llm_retry_limit()`), `Retry-After` honoured in both delta-seconds and
  IMF-fixdate forms and capped at 60s, locale-independent date parsing,
  jittered exponential backoff otherwise, and R's retryable set — expressed
  over this library's error shapes (an attached `response.status_code` and
  the requests timeout/connection exception types, because requests spells
  "429 Client Error" where httr2 says "HTTP 429") plus R's message-pattern
  list verbatim for injected `request_fn` errors. A non-retryable error
  raises from the first attempt, so a sentinel `request_fn` still proves
  exactly one call.
- **The BioPortal API key travels in an `Authorization` header** instead of
  the query string, where it was written into request logs at both ends and
  would be quoted by any warning recording the URL (0.2.3). **Request URLs
  are additionally redacted at capture** in `_safe_json` — before they reach
  failure records, timeout warnings, or the diagnostics frame — through the
  shared `text_safety.redact_secrets()`. Placement note for the execplan's
  open question: the URL-redaction *call sites* land here in E because E
  rewrites `_safe_json`; the redaction *pattern* they call is strengthened
  to R 0.2.5's structural `*_token` rule by chunk F, and these sites inherit
  that automatically.

### S10 chunk D — validation hardening

`validate_salmon_datapackage()` becomes metasalmon's validator: the typed,
accumulate-then-report issue system, the 0.2.6 tidy checks, and the
placeholder fill converged on current R. Everything here was verified by
**running both implementations over the same fixture packages** against a
pristine `git archive` of metasalmon `main` at `9d8f125` (2026-08-22):
seventeen single-defect corruptions of the shipped example plus one stacked
five-issue package matched **field-for-field across all five issue columns,
message bytes included**, and two whole written packages (the shipped example
and a blank-metadata fill probe) came out **byte-identical file-for-file**,
`datapackage.json` included.

- **The typed issue collector (hub backlog #91 / PARITY.md row 41, closed).**
  Structural findings accumulate into R's five-column frame (`issue_type`,
  `table_id`, `column_name`, `value`, `message`) across all **eight** typed
  categories — `dataset`, `tables`, `dictionary`, `codes`, `resource`,
  `columns`, `primary_key`, `composite_intent` — and the validator aborts
  once with the full list (ten-message preview, R's wording), never at the
  first problem with an untyped string. The raised `ValueError` carries the
  frame as `.issues`. The `codes` and `composite_intent` categories are new
  here in full: code values are canonicalized through their declared type on
  both sides of the comparison, and the WSP composite-intent check (route
  hints in metadata or the descriptor vs populated `cu_timeseries` signal
  columns) is ported whole. **This lifts the standing prohibition on
  cross-implementation issue-count verification** recorded in the execplan
  and in row 41: both sides now report the same issue set for the same
  broken package, so milestone checks may compare counts and categories.
- **`value_type` declarations are enforced, not just reported** (the #98
  exposure): a value that fails its declared type — including `date`, where
  R rejected DD-MON-YY bytes and this package's validator returned normally
  with a side-channel frame — is now a structural `columns` issue and the
  call aborts. Previously `validate_salmon_datapackage()` could not fail for
  any value-type mismatch at all.
- **metasalmon 0.2.6's tidy checks.** A declared primary key must identify a
  row: missing values in key columns and duplicated key tuples are errors
  (`tables` issues), and a key naming absent columns is a `primary_key`
  issue. Column names that look like data values — bare year-like names, or
  a shared numeric-suffix stem, across three or more columns — warn without
  ever erroring, in both validation modes; the message points at
  `pandas.melt()` where R points at `tidyr::pivot_longer()` (PARITY.md
  row 49, the only deliberate difference in the check). Unresolved
  `MISSING METADATA:` placeholders are surfaced as a default-mode warning
  naming each `file$column`; strict mode keeps reporting them as errors.
- **The placeholder fill converges on R, at the byte level (PARITY.md
  row 48, closed).** Blank `creator`, `contact_name`, `contact_email` and
  `license` gain R's `MISSING METADATA:` guidance; blank `title` and
  `table_label` are titleized from their identifiers via a verbatim
  `tools::toTitleCase` port; dataset, table and column-description prose is
  R's exact wording. `infer_dataset_metadata_from_resources()` and
  `infer_table_metadata_from_resources()` return placeholder-filled frames
  as R's do (titleized labels, `data/`-prefixed file names).
- **Two descriptor defects found by the byte differential, fixed.** A blank
  dictionary `required` wrote `constraints: {"required": true}` — the
  inverted claim, on every unlabeled-required column including the shipped
  example's RUN_TYPE and ESTIMATE_STAGE rows — because `iterrows()` hands a
  boolean-dtype NA back as a truthy float `nan`. And a blank `column_label`
  omitted the `title` key where R emits an explicit `null`.
- **Strict-mode review reporting uses R's messages and composition.**
  Placeholder, blank observation-unit-IRI, REVIEW-prefixed-IRI and
  malformed-placement findings are collected with R's message texts and
  row contexts; `validate_dictionary()` gains R's REVIEW-marker handling
  (default-mode warning, strict abort with R's wording) and R's per-field
  strict message (`Measurement columns require term_iri; missing in rows
  8.`). Reading a package whose declared resource file is missing now warns
  (`Resource file '…' not found, skipping`), as R has always done, and the
  default mode warns when `validate_semantics()` reports issues, naming the
  first three.
- **The missing example round-trip test** (the #100 exposure):
  `tests/test_example_round_trip.py` builds an SDP from the shipped 30-row
  example and validates it in **both** modes, pinning strict validation to
  **zero** issues and lenient validation to silence, plus a well-formedness
  gate over every shipped metadata CSV. metasalmon's counterpart pins its
  fuller 173-row example to exactly one known strict failure; that example
  is not shipped here (PARITY.md row 46, open), so the tiny example's
  zero-issue pin is the whole gate.

### S10 chunk B — the semantic pipeline retarget

Retargets the semantic pipeline onto the dictionary shape chunk A introduced:
`statistical_modifier` becomes the sixth reviewed dictionary slot, and the
code-level `method` role survives for `codes.csv` searches only. Everything
here was verified by **running both implementations over the same inputs**
against metasalmon `main` at `9d8f125`; the differential matched on every
probe — sources per role, all three crosswalks value-for-value, the codes
prefills, target discovery, bundle payload shape, the prompt's judged-slot
sentence, and gap detection.

- **Measurement columns discover a `statistical_modifier` target** —
  deliberately conservative, only when the column text (name, label, or
  description, underscores split) names an aggregation, so plain measurements
  gain no slot; the emitted query is the canonical aggregation word
  (`total` > `mean` > `maximum` > `minimum` > `peak`, mirroring R's ladder).
  `apply_semantic_suggestions()` maps the role to `statistical_modifier_iri`
  and no longer accepts `method`; auto-apply stays limited to variable,
  property, entity, and unit, and a modifier auto-fill additionally requires
  the column itself to name an aggregation.
- **The ranking-preferences data gains the three `statistical_modifier`
  rows** (smn's StatisticalModifierScheme first, then I-ADOPT, then STATO) —
  `data/ontology-preferences.csv` is again byte-identical to metasalmon's —
  and `sources_for_role("statistical_modifier")` serves the role from
  `smn` + `ols`, exactly R's list.
- **The bundle review names every role**: the payload carries the six
  dictionary slots plus `method` (no dictionary field; always
  `already_filled_or_not_requested` for column bundles), and the system
  prompt's opening instruction judges exactly the dictionary slots — naming
  `statistical_modifier`, never `method`, which is described as
  usedProcedure-style context instead. **`SEM_MODIFIER_EVIDENCE_REQUIRED`**
  lands *beside* the surviving `SEM_METHOD_EVIDENCE_REQUIRED`, downgrading a
  modifier accept whose column text names no aggregation.
- **A role-contract guard that states its own limited scope**
  (`tests/test_role_contract_guard.py`): it pins six of metasalmon's seven
  role surfaces — the prompt, the slot/role maps, the hint emitters, the
  retrieval filters, the deterministic validators, and the ranking
  preferences — and says plainly that the seventh (`role_boost`) is
  unreachable here because this package has no ranking-profile system (hub
  backlog #87, PARITY.md row 32). A tripwire test fails the moment a profile
  system appears, so the guard is extended rather than silently narrower.
- **Gap detection sees zero-candidate targets** (hub backlog #97, the same
  defect metasalmon fixed in PR #75): `suggest_semantics()` now attaches its
  discovered targets as a `semantic_targets` attribute, and
  `detect_semantic_term_gaps()` reports any target with no retrieval evidence
  at all — no suggestion row before `min_score`, no assessment of any
  decision — as `gap_detection_basis = "no_candidates"`, distinguishing
  "nothing found" from "found and rejected". The distinction is per target,
  not per column, and the scope/role filters apply to no-candidate targets
  exactly as to suggestion-backed ones. The explicit-`suggestions` path keeps
  its historical row-in/row-out behaviour.
- **`nuseds_estimate_classification_crosswalk()`** maps the NuSEDS
  `ESTIMATE_CLASSIFICATION` strings onto the released gcdfo Hyatt (1997)
  types (`gcdfo:Type1`–`Type6`), records `NO SURVEY THIS YEAR` and `UNKNOWN`
  as deliberate non-mappings, and links the multi-year relative
  classifications at scheme level (hub backlog #101).
- **All three NuSEDS crosswalks are wired into the package path** — the
  shared prefill engine fills `codes.csv` `term_iri` during `create_sdp()` /
  `infer_salmon_datapackage_artifacts()` for estimate-method,
  estimate-classification, and enumeration-method code values (matching on
  the word `enumeration` alone, because `ENUMERATION_METHODS` is plural and a
  `\bmethod\b` test can never match it), never overwriting an explicit
  caller-supplied IRI. Until now **no** crosswalk was wired here at all,
  although metasalmon has wired the estimate one since its initial commit —
  a previously undocumented divergence, registered as **PARITY row 47** in
  this change (hub backlog #102).

#### Fixed in passing

- **Measurement constraint and entity queries are role-shaped, as R's have
  been since era 0.1.7**: constraint text naming `natural`/`hatchery` becomes
  an origin query, and a spawner measurement's entity query becomes
  `population` (or `stock`/`population` when a sibling column names one). The
  era port pinned only the variable/property shaping, so the raw description
  leaked into these two searches — an undocumented divergence the chunk-B
  differential caught, which also cascaded into gap detection (a candidate
  matching the description text turned a genuinely-empty target into a
  `candidate_gap`).
- The bundle payload-shape test no longer asserts inside the injected
  `request_fn`, where the bundle path's provider-failure handling swallows
  `AssertionError` and lets a drifted payload pass vacuously — observed in
  this chunk: the old six-slot assertion kept passing, green, against the
  new seven-role payload until the assertions moved outside the request.

### S10 chunk C — the missing-value contract

metasalmon 0.2.4's canonical missing-value contract, completed. Most of it
was forward-ported early (PARITY.md row 21, landed at 0.1.7–0.2.0): every
reader already preserved a literal `"NA"` — a real fisheries gear code — and
only the empty field was missing. This chunk delivers the two pieces that
were not yet true, verified by **running both implementations over the same
inputs** against metasalmon `main` at `39818ce` (2026-08-22):

- **The token has one authority.** `metadata.csv_na_token()` mirrors
  `.ms_csv_na_token()` and returns `""`; every canonical CSV writer
  (`package_io`'s metadata, resource and suggestions writers, the
  `sdp_methods` extension-CSV renderer, the measurement-decomposition
  renderer) now passes it explicitly instead of relying on matching literals
  or on pandas' default `na_rep`, and `scripts/validate_sdp.py` reads through
  the shared `read_sdp_csv` instead of a bare `pd.read_csv()` whose default
  NA vocabulary destroyed the very tokens it was validating.
  `tests/test_missing_value_contract.py` guards the call sites (an implicit
  agreement that holds only incidentally is the thing that decays), pins the
  round trip **on the written bytes** — byte-identical to R `main`'s output
  for the same adversarial frame ("NA", "N/A", "null", "nan", "None",
  embedded commas/quotes/newlines, non-ASCII, a true missing and a true empty
  string) — and pins write→read→write as a fixed point.

- **The EML raw-token audit joins the contract, closing PARITY.md row 22's
  live divergence.** `_ERA_NA_TOKENS` (`("", "NA")`) is deleted; audit
  missingness is now "raw token trims to `csv_na_token()`", which is exactly
  R's `is.na(parsed_values)` under R's one-token read. Measured verdict
  changes, each matched against R `main`: a literal `NA` cell with no
  declared missing-value code is **accepted** (it was rejected here while R
  accepted it — the active interop hazard row 22 warned about), a padded
  `" NA "` cell is **accepted** (data after trimming), a whitespace-only cell
  still **aborts** as an undeclared non-empty missing token, a declared code
  the bytes never contain still **aborts**, and a declared `"NA"` code over
  literal-`NA` data now **aborts** ("declares missing-value code where the
  parsed value is not missing") exactly as current R does.

- **The era fixture corpora moved with the contract**, because their old
  bytes were unregenerable: both fixture families declared
  `missingValueCode = "NA"` over era-written bytes, which current R rejects
  (declared-but-present) and the converged audit here rejects identically.
  `tests/data/eml/` was regenerated against metasalmon `main` @ `39818ce`
  (the SDPs are now sdp-0.3.0-shaped as R's own test helper writes them; the
  four XML documents are canonically equal between R `main` and this package,
  with identical identifiers, which is this chunk's EML differential).
  `tests/data/knb/`'s era pair (`sdp-public`, `sdp-private`) kept its
  **v0.1.8 parity claim**: the derived artifacts were regenerated under the
  same era metasalmon v0.1.8 extraction and toolchain with ONLY the
  missing-value contract moved — the generator was proven first by
  reproducing all 22 committed era artifacts byte-for-byte from the unmoved
  inputs. (`sdp-full` had already converged at chunk A;
  `knb-manifest-v2.json` is a frozen legacy-schema fingerprint fixture and
  deliberately keeps its era values.) Migrating the era pair to current-main
  shape instead would have dragged unported KNB behaviours (chunk E scope)
  into this chunk, which is contractually undiluted.

One divergence found in passing by the byte differential — R fills more
metadata placeholders than this package and with different prose — is
registered as PARITY.md row 48 for chunk D rather than fixed here (48
because the concurrent chunk B had already committed a row 47 on its branch
— the numbering collision the registers' precedent exists for, caught by
running the hub's `check-parity-registers.py` before pushing).

### S10 chunk A — the sdp-0.3.0 method placement model (breaking)

Mirrors metasalmon 0.3.0's breaking change plus its post-0.3.0 fixes.
Everything here was verified by **running both implementations over the same
inputs** against metasalmon `main` at `e02111a` (the v0.3.0 release tree plus
the post-0.3.0 fixes, including the 2026-08-21/22 recon-defect wave), never by
reading R source alone; the four R-derived fixture families in `tests/data/`
were regenerated at that commit and each carries its provenance.

- **`column_dictionary.csv` loses `method_iri` and gains
  `statistical_modifier_iri`.** A statistical modifier is part of variable
  identity — a *mean* weight and a *maximum* weight are different variables —
  so it belongs in the dictionary. A method never was: a procedure shared by a
  whole table now lives in `tables.csv` `method_iri`, protocols are cited
  through `protocol_iri` / `protocol_citation` on `tables.csv` and
  `dataset.csv`, and a row-varying method lives in the data as a code column
  resolving through `codes.csv` `term_iri`. The rename reaches all nine
  affected modules (`metadata`, `dictionary`, `validation`, `package_io`,
  `sdp_methods`, `observation_structures`, `eml`, `measurement_decompositions`,
  `term_requests`); the semantic-pipeline retarget (`semantics`, `llm_review`)
  is chunk B, so until it lands measurements review five column slots and the
  bundle's method slot arrives `already_filled_or_not_requested`.

- **The vendored schema bundle and `SDP_SPEC_TAG` move to `sdp-0.3.0`
  together** (PARITY.md rows 27 and 38: the pin and the bundle must never name
  different spec eras). The bundle is a verbatim copy of the upstream
  `sdp-0.3.0` git tag — byte-identical to what metasalmon vendors — which has
  no `methods.schema.json`: the registry left the specification, so
  `SDP_METHODS_COLUMNS` is now a frozen legacy contract rather than a read of
  the bundle.

- **`migrate_sdp_methods()` migrates sdp-0.2.0 packages**, ported from
  metasalmon `main` so **every stop fires in the dry run as well as the real
  run** (the release tree checked the placement destination only after the
  dry-run return, so a clean preview could promise a migration the real run
  refused). It relocates what can be relocated mechanically and stops and
  reports on anything needing a judgement call: carriers disagreeing about one
  column, columns of one table bound to different methods, a method bound to
  only some measurement columns, bindings naming undeclared tables or no
  table/column at all, an existing `tables.csv` claim that disagrees, and a
  non-bool `dry_run`. `REVIEW:` bindings are dropped and reported; registry
  labels are reported toward the shared vocabulary. The rewrite is atomic —
  registry renamed aside first, restored on failure — and the legacy
  `iAdopt:methodIri` descriptor key is read by the migration (and only by the
  migration). The final R fixture suite landed as pytest before the code, per
  the execplan's logged decision, and a nine-case differential (three
  migrating shapes, five stops, one no-op) matched R stop-for-stop with
  byte-identical rewrites.

- **The registry is removed from every current-package surface with errors
  that point at the migration** — `validate_salmon_datapackage()`, EML export,
  and KNB publication all refuse a lingering `metadata/methods.csv`. The
  **reader and validator survive** (`read_sdp_methods()` /
  `validate_sdp_methods()`) as deliberate legacy read support: this package
  receives R-0.2.x-written packages that carry a registry (PARITY.md row 9).
  `write_sdp_methods()` stays a raising stub, its message now saying the
  registry **is removed** at SDP 0.3.0 and pointing at the migration.

- **Method and protocol placements get the absolute-IRI check the dictionary
  columns already had**: `tables.csv` `method_iri`/`protocol_iri` and
  `dataset.csv` `protocol_iri` are checked unconditionally (reported in the
  returned semantic issues), and strict validation (`require_iris=True`)
  blocks them exactly as it blocks a `REVIEW:` marker. Observation-structure
  validation now checks table-level and enumerated `sosa:usedProcedure` IRIs
  for shared-vocabulary shape instead of registry membership.

- **EML method steps come from the placements.** Table-level method/protocol
  fields and dataset-level protocol fields each emit a method step, and
  row-varying procedures actually used by the data are listed from their code
  resolutions. `write_eml_from_sdp()`'s `methods` return is now the placements
  frame and `used_methods` the used-procedure IRIs. Every vocabulary IRI the
  method path emits stays inside the reviewed closure — a table-level
  `method_iri` needs an accepted semantic-review ledger row and a
  vocabulary-snapshot entry; protocol IRIs are citations and are not gated.
  Measurement decompositions drop the `method` component role for
  `statistical_modifier`, for the same reason the dictionary did.

### Fixes folded into chunk A

- **A failed rollback inside the shared atomic writer no longer deletes the
  backup holding the original bytes**, and the warning now names that file
  (mirrors metasalmon 0.3.0's fix; `observation_structures` inherits it
  through the shared writer). The rollback also survives a destination that
  something replaced with a directory, instead of crashing past the restore.

- **`sdp_methods` now builds its IRI patterns from `metadata.R_SPACE_CLASS`**
  exactly as `eml` and `sssom` already did (hub backlog #86, PARITY.md
  row 33 discharged). Python's `\s` disagreed with R's TRE `[[:space:]]` on 8
  codepoints and rejected every one where R accepts, so this validator was
  the stricter side and could refuse SDP-extension IRIs metasalmon accepts.
  Verdicts for all 12 probe codepoints now match R exactly, pinned by a
  membership test like the ones `test_eml.py` and `test_sssom.py` carry.

- **The bundled `column_dictionary.csv` demo was corrupt as shipped**: two
  descriptions with unquoted commas shifted every later field, so RUN_TYPE
  parsed with `column_role` `" Fall)"` and ESTIMATE_STAGE with `value_type`
  `" near-final)"` — schema-invalid values in a file users are pointed at as
  a starting point (the same defect metasalmon fixed at 0.3.0; found
  independently by the hub's 2026-08-21 recon). The demo metadata and sample
  data are now byte-copies of metasalmon `main`'s (`e02111a`), which also
  picks up the recon-wave example fixes (resolving IRIs, ISO dates, the
  crosswalked codes) and closes a previously unregistered drift in the demo
  `dataset.csv` source citation.

- **`read_salmon_datapackage()`'s descriptor branch now coalesces the
  per-field `custom` keys** (`sdp:columnRole`, `sdp:unitLabel`, `sdp:unitIri`,
  `sdp:termIri`, `sdp:termType`, `iAdopt:propertyIri`, `iAdopt:entityIri`,
  `iAdopt:constraintIri`, `iAdopt:statisticalModifierIri`) before the bare
  field properties, as R always has. Found while porting the reader half of
  the flip: this reader had silently dropped semantic bindings and column
  roles from descriptor-first legacy packages that carry them only under
  `custom`. The legacy `iAdopt:methodIri` key is deliberately **not** read —
  the migration reads old descriptors directly, so a descriptor-only
  sdp-0.2.0 package keeps its method binding until migration relocates it.

### Fixes

- **A `datetime` observation dimension is accepted.** `_as_r_character()`
  rendered a typed instant as `"2024-01-31 10:00:00"` — a space, no `T`, no
  zone — which `_DATETIME_RE` can never match, so every datetime-typed
  observation dimension was rejected. That was **deliberate**: metasalmon had
  the same defect, from taking `as.character()` of the POSIXct its typed
  reader produces, and this package mirrored the rejection rather than
  diverging silently, reporting it to the hub instead. The hub adjudicated it
  as a metasalmon defect and fixed it there
  (`.ms_sdp_observation_typed_character()`); the mirror and its documentation
  are gone, and the helper is renamed `_typed_character()` because it no
  longer mirrors `as.character()`. A tz-aware instant now folds into UTC.

  The adjudication also found the reverse: **metasalmon, not this package, was
  wrong about parsing ISO-8601 instants.** `as.POSIXct()` has no ISO-8601
  entry in its default format list and silently truncated
  `"2024-01-31T10:00:00Z"` to midnight, collapsing two distinct instants on
  one date into a single grain key. `_parse_datetime()`'s
  `datetime.fromisoformat()` was correct throughout; metasalmon was brought
  into line with it. Nothing changed here for that half.

### Adjudication of the 0.2.0 descriptor divergences

The seven `write_salmon_datapackage()` differences 0.2.0 fixed by conforming
to metasalmon were re-decided on their merits under Brett's 2026-08-17 ruling
("if the Python implementation got it right, then update metasalmon").
**All seven fixes stand**, and three of them are not merely house style —
they are load-bearing for publication. `smn-data-pkg`'s strict publication
validator (`scripts/validate_package.py`) compares `schema.fields` to the
`column_dictionary.csv`-derived list with `==`, so an extra, missing or
differing key is an error: suppressing `title` when it equals `name`, and
emitting `constraints: {"required": false}`, each fail it, and a one-element
`primaryKey` array is rejected by name — `primaryKey must be 'pop_id'; found
['pop_id']`. Measured, not reasoned: a package written by metasalmon passes
that validator, and each of this package's pre-0.2.0 behaviours reintroduced
individually makes it fail. No change was warranted on either side.

### CI runs both dependency configurations

No behaviour change; a coverage change and a documentation correction.

`parity.yml`'s `python` job installed `.[test]` — `build` plus `pytest`, and
neither `[eml]` nor `[context]`. The single full-suite CI run was therefore
core-deps-shaped **by accident**, and the 94 extras-gated tests (EML, KNB,
context readers) ran nowhere: 499 passed / 97 skipped was the only result CI
had ever produced. The job is now a two-leg matrix — *core dependencies only*
(`.[test]`) and *with `[eml]` and `[context]` extras* (`.[test,eml,context]`)
— because each configuration is the only thing that can test the other's
claim: `KnbCoreDependencyTests` means nothing in a run that has the extras,
and the extras-gated tests mean nothing in a run that lacks them.

Each leg asserts its own configuration before running anything — the core leg
fails if `yaml`, `lxml`, `openpyxl`, `pypdf` or `xlrd` is importable, the
extras leg fails if any is not — so a typo in an extras list cannot turn the
extras leg into a second core-deps run that skips the tests it was added for
and still reports green.

`AGENTS.md` and `PARITY.md` row 30 both said "the core-deps CI job runs the
whole suite with neither extra installed", which read as a deliberate job
sitting alongside a normal one. There was only the one job, so the sentence
described an accident as design and implied broad coverage that existed
nowhere. Both are corrected, and `KnbCoreDependencyTests`' docstring with
them. Hub backlog #92.

## 0.2.1

**This release is a parity claim against metasalmon 0.2.1.** Built against the
commit that made that version current on `main` (`f675d91`), extracted
read-only with `git archive` and loaded with `pkgload::load_all()`, and
verified by **running both implementations over the same inputs**. Paired with
0.2.0 in one pull request because 0.2.1's per-resource schema URLs are read
through the loader 0.2.0 introduced, and building an interim shape only to
rewrite it would have been the more error-prone route. PARITY.md rows 39 and 40 are new.

### Fixes

- **Canonical calendar strings no longer depend on the C library that built
  the interpreter.** `strftime` hands `%Y` to libc, and glibc does not
  zero-pad a year below 1000 where the macOS/BSD implementation does, so a
  date declared `0001-01-01` keyed as `0001-01-01` on macOS and `1-01-01` on
  Linux. Canonical value keys are what decide whether a data column matches
  its own `codes.csv`, and `render_resource_frame` writes the same strings
  into package bytes, so the determinism this rung claims did not actually
  hold across machines.

  Every calendar rendering now builds its text by explicit padding
  (`resource_types._iso_date`, `._iso_seconds`) or by `date.isoformat()`,
  both pure Python. Three call sites outside the new typed reader carried the
  same defect and are fixed with it: the datetime branch of
  `observation_structures._normalize_typed_values` — whose *date* branch was
  already safe, which is what makes it an oversight rather than a choice —
  `_as_r_character`, and the EML calendar-value round-trip check, which would
  have rejected a valid pre-1000 date on Linux only.

  `tests/test_platform_determinism_guard.py` now fails on any `strftime` call
  in a package module, with an allowlist that must name what retires each
  entry. The guard exists because this failure is **invisible to a macOS
  developer** — the suite was green locally on every run while
  `test_canonical_keys_match_era_r[date]` failed in CI — which is the same
  class of decay `KnbCoreDependencyTests` was written for. PARITY.md row 40
  registers the open question of whether metasalmon's own date key is
  portable; the hub owns that side.

  *(Correction, 2026-09-25: this fix is not in the `v0.2.1` tag, and neither
  is PARITY.md row 40, which this entry's first paragraph counts as new. The
  tag names `f1d9b0e`, the release commit in pull request #10. The fix is
  `10d0616`, which that pull request committed after it and merged with it as
  `3fdd323`, the merge that made 0.2.1 the version on `main`. So `main` has
  carried the fix since 0.2.1 became current there, and the first tag that
  contains it is `v0.4.0`. The tag stays where it is (Brett, 2026-09-25), and
  `scripts/check-changelog-window.py` exempts this commit's lines under this
  heading for as long as this correction names it. Hub queue item B-201.)*

- **Per-resource schema URLs in `datapackage.json` are derived from the loaded
  SDP bundle** rather than composed from a hardcoded constant. 0.2.0 did this
  for the four core metadata resources; this completes it for the SDP
  extension resources (`sdp_methods`, `sdp_observation_structures`,
  `sdp_observation_components`), so **every** URI in a written descriptor —
  profile, rules, and per-resource schemas — now comes from one validated
  bundle. The constant remains as the fallback for a bundle that predates the
  v0.2 extension resources, which is not dead code: such a bundle has no
  `sdp_methods` entry at all.

  Composing the URL gives the *same answer* as reading it out of the vendored
  bundle, so a test against that bundle cannot tell the two apart. The
  regression test moves the bundle's own URLs and asserts both writers follow
  them.

- **Semantic ranking is reproducible across input orders.** metasalmon 0.2.1
  gave nine ordering sites the full tie-break key set
  `(-score, source, ontology, label, iri)`, because score alone is not a total
  order and — with `seed_semantics=True` — the top-1 pick becomes a written IRI
  in `column_dictionary.csv`. Seven of those sites have a counterpart here and
  already carried the key set; this release pins the property with a test that
  permutes the input and asserts one fixed order.

  The *locale* half of metasalmon's fix is inapplicable here: Python's
  `sorted`/`sort_values` are codepoint-ordinal (PARITY.md row 3). The two
  remaining sites — `.apply_embedding_rerank()` and
  `.ms_merge_semantic_target_candidates()` — have no counterpart because this
  package has neither an embedding rerank stage nor a retry retrieval pass;
  recorded as PARITY.md row 39 rather than left as an implied "delivered".

### Parity evidence

Driving `.score_and_rank_terms()` over the same six tie-heavy candidates under
four input permutations returns **one fixed order on both sides**. The orders
are not the same order — R ranks `gcdfo` above `smn` where this package does
the reverse — which confirms PARITY.md row 32's pre-existing ranking-profile
gap **live rather than by reading**, and is why the test asserts the property
0.2.1 added and not an order this package is registered as not sharing.

## 0.2.0

**This release is a parity claim against metasalmon 0.2.0.** Under the mirror
contract a version number here asserts that this package delivers the
behaviour of the metasalmon release with the same number — not a calendar date
and not a partial port. metasalmon's 0.2.x releases are deliberately untagged
history, so everything below was built against the commit that made **0.2.0
current on `main`** (`3fd1618`), extracted read-only with `git archive` and
loaded with `pkgload::load_all()`. Every behavioural claim was checked by
**running both implementations over the same inputs** rather than by reading
the R source. **metasalmon adopted C collation at 0.2.0**, so the byte
equalities claimed here need no locale caveat — unlike the 0.1.7 and 0.1.8
claims, which were measured against era R and do. Deliberate differences are
registered in [PARITY.md](PARITY.md); rows 35–37 are new here, and rows 21, 25
and 30 carry corrections this milestone produced.

### Breaking changes

- **`read_salmon_datapackage()` types data resources from the column
  dictionary.** The dictionary is the sole type authority: a column it declares
  is converted, a column it does not declare stays text rather than being
  guessed, and that is what makes the write → read → write round trip lossless.
  A value that does not satisfy its declared `value_type` **keeps its exact raw
  token** rather than being silently accepted, rounded, clamped or made
  missing, and the mismatch is reported as a structured validation issue.
  Unparseable values, a fractional `integer`, an `integer` or `number` whose
  precision or magnitude a double cannot hold, and a `datetime` finer than the
  representation can carry are all detected by an actual round trip — token
  versus the shortest rendering of the value it produced — not by digit or
  exponent thresholds, which misclassify in both directions at the boundaries.
  New module `resource_types.py`.

  **Logged decision: `integer` reads as `float64`, not nullable `Int64`.**
  metasalmon reads both `integer` and `number` with `readr::col_double()`
  because `col_integer()` silently `NA`s past 2^31. `Int64` would be *exact*
  past 2^53 where a double is not — so an `Int64` column would have to accept
  `9007199254740993`, a token metasalmon reports as beyond exact numeric
  precision. The float keeps every mismatch verdict identical across the two
  implementations, and the raw token is preserved either way. PARITY.md row 35.

- **`write_salmon_datapackage(overwrite=True)` no longer empties the package
  directory.** It replaces only the files it owns — the `metadata/` SDP CSVs,
  the `data/` resources declared in `tables.csv` (including any a previous
  write declared and this one does not), `datapackage.json`, and the ownership
  sentinel — and preserves everything else: reviewed SSSOM mapping sets,
  ordered measurement decompositions, EML and EDH XML, `eml-mapping.yml`,
  review notes, the reproducibility manifest, and `publication/` artifacts. The
  read → edit → write loop silently deleted all of them. The new `prune=True`
  restores the previous behaviour and requires `overwrite=True`; `create_sdp()`
  gained the same argument.

- **`infer_value_type()` answers from the class, not from the values.** A
  `datetime64` column whose values happened to all be midnight used to infer
  `"date"`. This is public API here (PARITY.md row 5), so it is a behaviour
  change for callers. metasalmon 0.2.0 fixed the mirror image from the other
  side — its `Date`-before-`POSIXt` test meant `"datetime"` was never inferred
  at all and timestamps round-tripped as dates. A single midnight timestamp is
  a real instant, and a heuristic that erases its time component silently
  rewrites data on the round trip.

- **Newly written descriptors derive every URI from the loaded SDP bundle.**
  `profile`, `sdp.profile`, `sdp.rules`, `sdp.specVersion` and the per-resource
  metadata schema URLs now all come from one validated document rather than
  from constants in Python source, so an upstream identifier change is
  followable rather than fatal. The metadata resources in `datapackage.json`
  previously carried no `schema` and no `description` at all.

### New

- **A remote SDP schema loader**, `sdp_schema.load_sdp_schema()`, remote-first
  with the vendored bundle as fallback and a per-process cache, mirroring
  `.ms_load_sdp_schema()`. `source="remote"` aborts rather than silently using
  a stale bundle; `"auto"` warns once and falls back; `"vendored"` never
  reaches the network. Identity is **derived** from the loaded bundle and only
  checked for internal self-consistency — asserting it against a constant is
  what made an upstream `$id` migration unfollowable in metasalmon 0.1.x.

  **It is born pinned to the `sdp-0.2.0` tag**, not to `main`. metasalmon's own
  default names `main`, which was `sdp-0.2.0`-shaped when 0.2.1 shipped and is
  `sdp-0.3.0`-shaped now, so following it literally would fetch a bundle from a
  spec era this package does not implement. Overridable through
  `METASALMONPY_SDP_SCHEMA_BASE_URL` / `set_sdp_schema_base_url()`, and both the
  source and the base URL are read at **call** time. PARITY.md row 38.

- **`validate_salmon_datapackage()` returns real issues.** The `issues` frame
  was an unconditionally empty `DataFrame(columns=["message"])`; it now carries
  R's issue columns (`issue_type`, `table_id`, `column_name`, `value`,
  `message`) and reports every declared type the data did not satisfy.

- **`text_safety.redact_secrets()`**, mirroring `.ms_redact_secrets()`, applied
  where external text is **captured** rather than where it is displayed: a
  provider failure stored on the exported `semantic_llm_assessments` attribute
  is written to CSV, so a display-time redactor is already too late. Applied at
  the LLM assessment capture, the update check, and the schema loader's remote
  failure. `knb_publication._redact` stays separate for now — its output is
  pinned against R fixtures, and metasalmon collapses the two redactors at
  0.2.5.

### Fixes

- **Reviewed sidecars survive a rewrite** (the read → edit → write loop above).

- **`write_salmon_datapackage()` refuses to write through a symbolic link.**
  `Path.exists()` follows links, so a `data/` or `metadata/` replaced by one
  would make every managed child resolve outside the package and be deleted
  there. The package root, every managed path component, and the legacy
  root-level metadata shadows are all checked — and checked **before**
  `tables.csv` is parsed, because the managed-path inventory reads it. A root
  spelled with a trailing `..` is refused outright: `readlink(2)` resolves
  every component but the last, so `link/..` inspects `..` inside the target
  and the root then denotes an unrelated directory. `create_sdp()` replaces its
  own outputs rather than writing through them, because a hard-linked
  `README-review.txt` or `semantic_suggestions.csv` would otherwise truncate a
  shared inode outside the package.

- **Typed resource columns are written back canonically.** A float 100000.0
  would otherwise reach disk as `100000.0` and a logical as `True`, so a
  package read and written straight back would not reproduce its own bytes.

- Four descriptor divergences from metasalmon, **all found by driving both
  writers over the same package** and none of them deliberate: the field
  `title` was suppressed when it equalled the column name (R emits it whenever
  `column_label` is non-blank); `constraints` was emitted as
  `{"required": false}` for every column (R emits the block only for a required
  one); a single-column `primaryKey` was written as a one-element array (R
  writes the scalar); and the dataset **contact** contributor was missing
  entirely. A blank `temporal_start` also produced `"temporal": {"start": "",
  "end": ""}`, because `pd.notna("")` is true.

- **`column_dictionary.csv` renders logicals as `TRUE`/`FALSE`**, not Python's
  `True`/`False`, and `datapackage.json` ends with a newline as
  `jsonlite::write_json` does. With those two, **every file in a package this
  release writes is byte-identical to metasalmon's** for the same inputs — see
  below.

- A data resource a previous write declared and this one does not is removed,
  with a warning naming it. Retaining it would leave undeclared data that
  validation never looks at but a hand-made ZIP would carry.

### Parity evidence

An SDP written by metasalmon at `3fd1618`, read here and written straight back,
reproduces **every file byte-for-byte**: `data/obs.csv` (including `100000`,
`0.1`, `1234567890123456`, `TRUE`/`FALSE`, ISO dates and
`2024-01-31T10:00:00Z` datetimes), all four `metadata/` CSVs, and
`datapackage.json`. That package is committed as
`tests/data/resource_types/r-package/`. R then reads and validates the
Python-written copy with no issues, and the type mapping is exactly parallel —
`character/numeric/numeric/logical/Date/POSIXct` against
`str/float64/float64/boolean/date-object/datetime64`.

Token-level fidelity was measured the same way: **524 observations** across 166
tokens and six declared types (conversion verdict, canonical key, lossiness,
significant digits, decimal exponent) were compared against the R
implementation. All agree except two families, both pinned as tests rather than
papered over:

- the canonical *display* key for a token outside the double range (`1e309`,
  `1e-400`, `5e-324`, …), because `readr::parse_double()` clamps a runaway
  exponent to ±307 where `float()` saturates. Both sides still report the token
  as beyond exact numeric precision, so no validation verdict differs;
- the canonical key for a sub-microsecond instant **before** the epoch, where
  R's POSIXct carries −9.999930625781417e-07 for what Python represents exactly
  as −1e-06, so R appends its disambiguating `@` suffix and this package does
  not. Both sides accept the token.

The consequence of PARITY.md row 21 is now visible in a new place and is
recorded there: a literal `NA` in a **declared numeric** column is a value-type
mismatch here and was missing under era R, whose reader still took
`na = c("", "NA")`. This package agrees with metasalmon 0.2.4 onward.

### Internal

- `metadata.SDP_PROFILE_VERSION` resolves through the loader at access time
  rather than being a module constant evaluated at import — an import-time read
  would have turned `import metasalmonpy` into a network call.
- `tests/conftest.py` pins the suite to the vendored bundle, as metasalmon's
  suite pins `sdp_schema_source = "vendored"`. The gap that pin left in
  metasalmon — nothing ever exercised a *successful* remote fetch — is closed
  here with an injected fetcher.
- `observation_structures` renders typed values through R's `as.character()`
  semantics before comparing them against raw `codes.csv` text; `str(2019.0)`
  is `"2019.0"` and matches nothing.

## 0.1.8

**This release is a parity claim against metasalmon 0.1.8.** Under the mirror
contract a version number here asserts that this package delivers the
behaviour of the metasalmon release with the same number — not a calendar date
and not a partial port. Everything below was built against metasalmon at the
**v0.1.8 tag**, extracted read-only and loaded with `pkgload::load_all()`, and
every behavioural claim was checked by **running both implementations over the
same inputs** rather than by reading the R source. The committed fixtures under
`tests/data/sdp-extensions/` and `tests/data/knb/r/` are unmodified R v0.1.8
output, generated under `LC_COLLATE=C`. Deliberate differences are registered
in [PARITY.md](PARITY.md); rows 29–32 are new here, and rows 17, 18, 20, 22,
23, 25, 26 and 27 carry corrections found while re-verifying the register
against metasalmon 0.3.0.

### What the differential runs showed

Measured, not asserted. For the same inputs:

- `metadata/methods.csv`, `observation_structures.csv`,
  `observation_components.csv` and the updated `datapackage.json` written here
  are **byte-identical** to R's, including canonical ordering — Python rewrote
  R's own files from reversed row order and reproduced the bytes exactly.
- `reproducibility/manifest.json` is **byte-identical apart from the two
  provenance values** that name the writer (PARITY.md row 29).
- `extract_sdp_observations()` returns the same structures, in the same order,
  with the same columns, rows and dictionary-derived types as R.
- An **expanded** KNB dry run over an SDP carrying a reproducibility manifest,
  a methods registry and observation structures plans the same 20 objects in
  the same order, with **every PID and every object checksum identical to R's**
  except the resource map, whose bytes differ only in XML formatting and which
  is `ET.canonicalize`-equal (PARITY.md rows 4 and 18). The EML document is
  `ET.canonicalize`-equal to R's, including which registry methods it asserts
  and which it omits.
- `apply_semantic_suggestions()` returns R's exact value for all three
  strategies, including the semicolon-joined multiple constraints.

### Added

- **SDP procedure registry, read and validate.** `read_sdp_methods()` and
  `validate_sdp_methods()` read the optional `metadata/methods.csv` with its
  exact closed schema, canonical `(dataset_id, method_iri)` ordering, absolute
  IRIs, per-dataset uniqueness, static `column_dictionary.method_iri` coverage
  and `datapackage.json` inventory. **`write_sdp_methods()` is deliberately
  not implemented** and raises with the reason: SDP 0.3.0 removes the registry
  from the specification, so a writer would exist only to be deleted in the
  same replay (PARITY.md row 9).
- **Measure-specific observation structures.**
  `read_sdp_observation_structures()`, `write_sdp_observation_structures()` and
  `validate_sdp_observation_structures()` handle the paired
  `metadata/structure/observation_*.csv` resources. Validation enforces
  complete one-structure-per-measure coverage, required dimension grain, typed
  repeated-value invariance, static and row-varying procedure resolution
  (including enumerated codes that no current row uses), and the canonical
  descriptor inventory — and is unchanged when the extension is absent. The two
  CSVs and the descriptor are staged and installed as **one rollback-capable
  transaction**, then re-validated from the bytes on disk.
- **`extract_sdp_observations()`** produces one deterministic normalized table
  per declared measure-specific structure, cast through the dictionary's
  `value_type`, without claiming RDF Data Cube conformance.
- **Reproducibility manifests.** `read_sdp_reproducibility_manifest()`,
  `write_sdp_reproducibility_manifest()` and
  `validate_sdp_reproducibility_manifest()` bind an explicit inventory of
  reviewed selections, workflow, provenance and source records to exact paths,
  media types, sizes and SHA-256 digests in `reproducibility/manifest.json`.
  The writer never discovers files, and validation is **closed over the exact
  directory contents**, so an editor backup or a private note cannot reach a
  public repository.
- **`apply_semantic_suggestions(strategy="reviewed")`** applies explicit
  accepted review decisions. Reviewed and LLM-reviewed selections now preserve
  **multiple constraints for one measurement** as a deduplicated,
  first-occurrence-ordered, semicolon-separated `constraint_iri`; lexical
  `"top"` and all non-constraint roles stay single-winner.
- **Expanded KNB publication.** `publish_sdp_to_knb(representation="expanded")`
  deposits the closed SDP inventory as individually named, EML-documented
  DataONE objects with package-relative PROV-O `atLocation` statements, instead
  of a ZIP. It includes validated SSSOM, decomposition, methods,
  observation-structure and reproducibility artifacts, and can reconstruct the
  exact SDP hierarchy without publishing unrelated files. `"archive"` remains
  the default.
- **EML method steps.** `write_eml_from_sdp()` documents the procedures
  actually used by observed measurements — with method and protocol IRIs,
  versions, descriptions and citations — and returns both the complete registry
  (`methods`) and the asserted subset (`used_methods`). Unused registry
  alternatives are **not** asserted as performed, and a method annotated on a
  non-measurement column is not a measurement procedure.
- **The vendored SDP schema bundle**, taken verbatim from the upstream
  `sdp-0.2.0` **tag** (not `main`, which is 0.3.0-shaped and no longer carries
  `methods.schema.json`). `metadata.SDP_PROFILE_VERSION` is now read from it,
  discharging the retirement condition the 0.1.7 constant recorded.

### Changed

- The reviewed semantic-selection ledger defaults to the extended
  `reproducibility/` layout, with the legacy root-level path retained as a
  compatibility route for already-reviewed packages.
- Supplementary EML objects may be non-ZIP artifacts named by a safe relative
  path; only `application/zip` objects declare `compressionMethod`, and
  `entity_type` distinguishes an expanded artifact from an archive.
- Generated SDP descriptors and the vendored bundle use the canonical
  `salmon-data-mobilization.github.io/smn-data-pkg` publication URLs. These are
  values stamped into output; nothing fetches them.
- The reviewed QUDT-to-EML unit crosswalk covers both HTTP and HTTPS forms of
  QUDT `Individual` (`INDIV`) and `Count`.

### Fixed

- **KNB publication artifacts were published as `0600`.**
  `_atomic_write_raw()` inlined `tempfile.mkstemp` + `os.replace`, both of
  which preserve mkstemp's owner-only mode, so the recovery manifest, the
  resource map and the SDP archive were unreadable to collaborators and to a
  web server. It now routes through `atomic_io`, the module written to prevent
  exactly this (PARITY.md row 24). Every publication write goes through that
  one function; a regression test asserts the resulting mode matches a plain
  write under two umasks, and fails on a reverted build.
- **A missing `match_type` no longer discards every candidate.** The optional
  provider field now contributes to ranking and an absent one scores as
  unclassified, matching `.match_type_score_profiled()` on every probed value.
  Several providers never populate it.
- **The bundled demo dictionary no longer asserts a nonexistent IRI.** Organism
  counts use QUDT `Individual` as their unit and the released Salmon Domain
  Ontology `smn:Abundance` as their property. The former `property_iri`, QUDT
  `NumberOfOrganisms`, does not exist — and a counting unit is not a substitute
  for the ecological property being measured. This demo is copied by users and
  fed to LLMs as context, so a wrong IRI here propagates.

### Dependency boundary

- **The deterministic SDP archive builds on core dependencies again.** The
  reviewed-ledger *binding* assertions moved from the artifact-inventory helper
  into the publication preflight (PARITY.md row 34). Keeping them in the helper
  — where R keeps them, because `yaml` is a hard Import for metasalmon — made
  `_write_sdp_archive`, a pure pandas + `zipfile` path, require the `[eml]`
  extra through a three-call chain with no import statement recording it.
  Behaviour is unchanged for every reachable caller and the assertions now fire
  earlier, before any archive is written. `KnbCoreDependencyTests` blocks
  `yaml` from `sys.meta_path` so the property is enforced in developer
  environments too, not only in the core-deps CI job.

### Register corrections

Re-verifying PARITY.md rows 16–28 against metasalmon 0.3.0 found seven claims
that were wrong or stale. They are corrected in place, and one is a live
interop hazard rather than a documentation nit:

- **Row 22 was reassuring about a divergence that is now real.** The era-NA
  split does change EML audit verdicts against metasalmon ≥ 0.2.4: R accepts a
  literal `NA` cell that this package's audit rejects. Now stated as live, with
  the milestone that closes it.
- Row 17: R allowlists two reviewed `zip` versions, it does not pin 3.0.1. The
  same stale claim was repeated in `knb_archive.py` and a test comment.
- Row 18: the ORE and SystemMetadata documents are `ET.canonicalize`-equal, not
  byte-equal; the manifest and fingerprint payload genuinely are bytes.
- Row 20: metasalmon adopted C collation at **0.2.0**, not 0.3.0.
- Row 23: the `\t"z"\t` trim boundary was asserted but unverified. Measured and
  pinned by a regression test.
- Row 25: reclassified from Idiom to **Gap** — the text read converged at R
  0.2.0, the typing did not.
- Row 26: 21 probe values, not twenty; and percent-encoding is a measured
  divergence rather than an agreeing case, now pinned.
- Row 27: the two implementations stamp different spec versions (R 0.3.0
  declares `sdp-0.3.0`).

## 0.1.7

**This release is a parity claim against metasalmon 0.1.7.** Under the mirror
contract a version number here asserts that this package delivers the
behaviour of the metasalmon release with the same number — not a calendar
date and not a partial port. Everything below was built against metasalmon at
the **v0.1.7 tag**, extracted read-only and loaded with `pkgload::load_all()`,
and every behavioural claim was checked by running both implementations over
the same inputs rather than by reading the R source. Deliberate differences
are registered in [PARITY.md](PARITY.md) rows 10-28.

The milestone landed as five chunks: SSSOM 1.1, measurement decompositions,
reviewed EML 2.2.0 export, KNB/DataONE publication with the deterministic SDP
archive, and this final chunk of era inference corrections. Their notes follow
below.

### Final chunk — era SDP-inference corrections

Mirrors metasalmon 0.1.7's "Corrected SDP inference and semantic matching
defects found while exercising the package on the PSC Fraser Sockeye detailed
release" entry, item by item.

- **Terminal ID qualifiers no longer misclassify quality fields.** A name whose
  last `id`/`key` token is followed by a qualifier token (`quality`,
  `confidence`, `accuracy`, `grade`, `score`) describes the quality of an
  identification, so `id_quality` is an attribute — or a categorical, when the
  column is a factor. `infer_column_role()` is now a node-for-node port of the
  0.1.7 function, including the name tokenizer, the identifier-ish
  (`station_number`) and sample-size heuristics, the method/protocol lane, the
  unit-bearing-header hint and the year-like value check that Python never had.
  Over thirty name/value pairs Python answered thirteen differently from R
  before this change and none after.
- **Nullable identifiers are not made required.** An identifier column carrying
  a missing or blank-after-trim value is left undecided rather than declared
  required — declaring it required makes the package fail its own validation.
  The old name-based fallback that marked anything ID-shaped required is gone,
  as it is in R.
- **A primary key must be able to be one.** `infer_table_metadata_from_resources()`
  now names the first ID-shaped column that is complete *and* unique, instead
  of the first ID-shaped column outright.
- **Profile versions follow the vendored rules.** A blank `spec_version` is
  filled from `metadata.SDP_PROFILE_VERSION` rather than the frozen
  `sdp-0.1.0` literal, and `datapackage.json`'s `sdp.specVersion` reads the
  same constant (PARITY.md row 27).
- **Custom HTTP(S) rights URLs remain URL licence descriptors.** The licence
  field now produces R's descriptor — the named OGL/CC-BY/MIT entries, a
  `{path: …}` descriptor for a canonical HTTP(S) URL, and an error for
  anything else — instead of wrapping any string as `{name: …}` (PARITY.md
  row 26).
- **Biology-bearing query tokens are retained.** `smolt`, `fry` and `juvenile`
  join the organism vocabulary, the count-like test matches R's four-way rule,
  and the whole-variable query keeps the life stage: `recruit abundance`,
  `smolt abundance`, `fry abundance`, and `effective female spawner abundance`
  for the effective-female and eggs-not-spawned shapes. Over eighty role
  queries driven from era R, Python now matches on every count-like case.
- **OWL-class metadata is preserved.** `apply_semantic_suggestions()` writes
  `term_type` alongside `term_iri`, taking the candidate's native ontology type
  (`owl_class`, `owl_object_property`, `skos_concept`) instead of stamping
  every whole-variable term `skos_concept`. Nothing wrote `term_type` here
  before, which made a Python-produced dictionary unexportable by the EML
  writer's `term_type` check. `unit_label` is filled from the accepted unit
  candidate in the same pass, as in R.
- **QUDT serves the property role**, searching `qudt:QuantityKind` rather than
  `qudt:Unit` and reporting `match_type = "quantity_kind"`;
  `sources_for_role("property")` gains `qudt` in R's exact position.
- **An explicit source list is an allowlist on the way out as well as in.**
  Results are filtered to the declared sources, so an injected `search_fn`
  cannot widen a deliberately bounded source set.

### Two reader/validator defects closed

- **SSSOM reference validation uses TRE's character classes, not Python's
  `\s`.** `sssom.R` writes `[[:space:]]` in five validators and calls `grepl()`
  without `perl = TRUE`, so TRE resolves them: U+00A0, U+0085, U+2007, U+202F
  and U+001C are *not* whitespace to R, and Python's `\S` was rejecting
  `author_id` values R accepts. The enumerated memberships now live once in
  `metadata` and are shared with `eml`, which had already been fixed
  (PARITY.md row 28). `measurement_decompositions` is deliberately untouched:
  R passes `perl = TRUE` there, and PCRE's `[[:space:]]` really is ASCII-only.
- **Data resources go through the shared SDP reader.** `read_salmon_datapackage()`
  and the bundled Darwin Core field table were the last bare `pd.read_csv()`
  calls, applying pandas' whole default NA vocabulary (`null`, `N/A`, `nan`,
  `<NA>`, `None`, …) and skipping readr's `trim_ws`. A gear code of `null` was
  destroyed on read, and a whitespace-padded header survived into the parsed
  frame — where it then passed the EML raw-token audit that R aborts on.
  Resources are now text-typed, which is where R goes at 0.2.0 (PARITY.md
  rows 21 and 25).

### Deterministic SDP archive

Contract parity with `R/knb-sdp-archive.R` at v0.1.7, re-verified for this
release: identical closed inventory and radix member order, identical
`file_name`/`dataset_id`/`format_id`/`media_type`, identical fail-closed
behaviour (reserved publication paths, absolute paths and dot segments
refused; symlinked members refused; a missing required artifact refused;
output confined to `publication/` with a `.zip` extension; an existing archive
with different bytes needs `overwrite`), and a stable idempotent rewrite.
Bytes are **not** comparable to R's — miniz and zlib emit different deflate
streams — so this module defines its own determinism reference
(`metasalmonpy-zipfile-1`) whose sha256 is pinned in `tests/data/knb/expected.json`
(PARITY.md rows 4, 17, 18).

### Earlier 0.1.7 chunks

- Fixed a batch of parity defects found by adversarial review of the 0.1.7
  chunks, each reproduced against metasalmon at the v0.1.7 tag.
  - **One CSV reader for the whole package.** `metadata.read_sdp_csv()` now
    backs every metadata, dictionary, vocabulary and reviewed-sidecar read.
    It mirrors readr's `trim_ws = TRUE` (headers and fields, inside quotes as
    well as outside, applied *before* the missing token is matched), which
    pandas does not do at all — a dictionary written as
    `demo-salmon-2026, counts, count, ...` validated in R and failed here. It
    also preserves a literal `"NA"` everywhere, where the EML and
    decomposition readers used to destroy it while `package_io` kept it; that
    asymmetry let a dictionary `constraint_iri` of `NA` demand a
    `semantic_vocabulary.csv` row that the vocabulary reader made impossible
    to write. Preserving `"NA"` follows metasalmon 0.2.4 ("NA" is a real
    fisheries gear code) rather than the 0.1.7-era `na = c("", "NA")`.
  - **Undeclared EML missing tokens are decided on the parsed value.** R
    derives missingness from the frame readr parsed with `trim_ws = TRUE`, so
    a cell of three spaces, or of `" NA "`, is an undeclared non-empty missing
    token. Matching the raw untrimmed token accepted data R refuses.
  - **SSSOM multi-valued references drop one trailing empty piece**, matching
    `strsplit(value, "|", fixed = TRUE)`. `author_id = "psc:PSC-CV-000900|"`
    read fine in R and its written SDP then failed validation here. Leading
    and interior empty pieces are still refused, as in R.
  - **Written artifacts use the umask default** (0644 typically) instead of
    the 0600 `tempfile.mkstemp()` hard-codes and `os.replace` preserves. This
    affected every SSSOM mapping set and manifest, the measurement-
    decomposition CSV and manifest, and reviewed EML — all published as
    private-to-owner files. Shared in the new `atomic_io` module.
  - **`overwrite` is a strict boolean**, mirroring R's `isTRUE()`;
    `overwrite="no"` replaced a differing EML document.
  - **`_as_numeric` screens C `strtod`'s grammar** before delegating to
    Python. `float()` accepted `"1_000"` as 1000 (PEP 515) and non-ASCII
    digits, both of which R rejects, and rejected `"0x1A"`, which R reads as
    26. The underscore direction turned a thousands-separated typo into a
    validated observation.
  - **The EML mapping sidecar parses like `yaml::read_yaml`.** Duplicate map
    keys are refused (PyYAML silently kept the last), and timestamps stay
    verbatim strings, so an unquoted `publication_date: 2026-01-01` — which R
    accepts — no longer fails the sidecar's JSON-Schema string check. Merge
    keys still resolve.
  - **`[[:cntrl:]]` and `[[:space:]]` mirror TRE, not ASCII.** metasalmon
    calls `grepl()` without `perl = TRUE`, so both classes are Unicode-aware:
    U+0085 in an entity name and U+3000 in a PID are rejected by R and were
    accepted here, while U+00A0 is whitespace to neither. The exact
    memberships were enumerated by running `grepl()` over every codepoint.
  - New coverage for the supplementary-object (`otherEntity`) path, which had
    none, using the previously unused R-generated `eml-supplementary.xml` and
    `expected.json["supplementary"]` fixtures.
- Ported metasalmon 0.1.7's KNB/DataONE publication (S10 milestone 0.1.7,
  chunk 4): `publish_sdp_to_knb()` in `knb_publication.py` plus the
  deterministic SDP archive in `knb_archive.py`, mirroring
  `R/knb-publication.R` and `R/knb-sdp-archive.R` at the v0.1.7 tag. That is
  the era shape only: one named SDP archive (`representation = "archive"`)
  with the legacy `sdp_artifact` role still read, aggregated and audited;
  the expanded representations, archive overwrite semantics and upload retry
  hardening added in later releases are deliberately not imported. The
  credential-free, network-free dry run plans the closed object set, builds
  and validates the OAI-ORE resource map, and writes the schema-version-3
  recovery manifest; live publication additionally requires an explicit
  `confirm=True` over a pre-existing exact reviewed manifest, confirmed
  redistribution rights for public deposits, a server-verified DataONE
  subject matching the EML metadata-provider ORCID, per-object byte,
  SystemMetadata and independent-checksum readback, anonymous-denial proof
  for private deposits, and a fresh catalog graph check before any status
  reaches `complete`. The adapter boundary is exactly the fourteen v0.1.7
  methods, injectable via `set_knb_adapter()`; the default implementation
  speaks the DataONE v2 REST API with `requests` rather than
  `dataone`/`datapack` (PARITY.md entry 16). Identifiers, the plan
  fingerprint payload and its SHA-256, and the manifest JSON bytes are
  byte-exact with R, and the ORE and SystemMetadata documents are
  `ET.canonicalize`-equal to R's; the SDP ZIP and EML documents are
  contract-level only, with the consequences disclosed in PARITY.md entries
  17-18. Fixtures in `tests/data/knb/` were generated by running metasalmon
  at v0.1.7; no test touches the network. Live publication needs the new
  `metasalmonpy[knb]` extra.
- Ported metasalmon 0.1.7's reviewed EML 2.2.0 export (S10 milestone 0.1.7,
  chunk 3): `write_eml_from_sdp()` in `eml.py`, mirroring `R/eml-export.R` at
  the v0.1.7 tag — the mapping-sidecar contract and its required-field
  errors, deterministic document construction, UUIDv5 package/series/object
  identifiers, and XSD validation. The builder is stdlib ElementTree; lxml
  (libxml2, the engine behind `emld::eml_validate`) and PyYAML live in the
  optional `metasalmonpy[eml]` extra behind an up-front gate mirroring R's
  `requireNamespace("emld")`. The EML 2.2.0 schema set is vendored from emld
  0.5.3 with its LICENSE. Parity is structural (`ET.canonicalize`) because
  libxml2 and ElementTree format differently, but every identifier matches R
  exactly; fixtures in `tests/data/eml/` were generated by running metasalmon
  at v0.1.7. See PARITY.md rows 14-15.
- Ported metasalmon 0.1.7's ordered measurement-decomposition artifacts (S10
  milestone 0.1.7, chunk 2): `read_sdp_measurement_decompositions()`,
  `write_sdp_measurement_decompositions()`, and
  `validate_sdp_measurement_decompositions()` in
  `measurement_decompositions.py`, mirroring `R/measurement-decompositions.R`
  at the era shape (identical at the v0.1.7 and v0.1.8 tags). The closed
  16-column schema, era role vocabulary — including the transitional
  `method` role that 0.3.0 later replaces with `statistical_modifier` —
  matched/gap state rules, contiguous per-measurement component order,
  semantic-component uniqueness, `value_of_dimension` relations, dictionary
  slot closure (semicolon-separated constraints checked separately), strict
  byte contract (UTF-8, no BOM, LF-only, trailing LF), symlink refusal, and
  the SHA-256-bound `measurement-decompositions.json` manifest all match R
  0.1.7. The canonical CSV serializer is byte-identical to R's
  (`tests/data/decompositions/` fixtures are generated by the R
  implementation at the v0.1.8 tag and asserted by sha256); manifest
  provenance honestly names this writer and validation accepts SDPs written
  by either mirror (PARITY.md entry 12).
- Ported metasalmon 0.1.7's strict SSSOM 1.1 support (S10 milestone 0.1.7,
  chunk 1): `read_sssom_mapping_set()`, `write_sdp_sssom()`, and
  `validate_sdp_sssom()` in `sssom.py`, mirroring `R/sssom.R`. Reviewed
  mapping sets are read from embedded-TSV with a strict byte contract
  (UTF-8, no BOM, LF-only, trailing LF), complete CURIE declarations, the
  alignment-only profile (no decomposition columns, no literal
  assignments), and version-scoped `sssom:NoTermFound` gap records; writes
  are canonical, deterministic, atomic, overwrite-safe, and bound to
  `metadata/semantic/mapping-sets.json` by SHA-256. The canonical
  serializer is byte-identical to R's (`tests/data/sssom/` fixtures are
  generated by the R implementation and asserted by sha256); manifest
  provenance honestly names this writer and validation accepts SDPs
  written by either mirror (PARITY.md entries 10-11).
- No version bump yet: the branch accumulates the 0.1.7 milestone; the
  parity claim moves to 0.1.7 only when the milestone completes.
- Replaced the stub `smn` and `gcdfo` term indexes with real implementations
  ported from metasalmon: Turtle parsing of the eleven SMN modules
  (`term_search_smn.py`), RDF/XML parsing of the gcdfo ontology, I-ADOPT role
  flags and pipe-joined `role_hints` (including the `statistical_modifier`
  hint, carried forward from metasalmon 0.3.0 so the flag never has to be
  retrofitted), and the shared 16-column index contract. `find_terms()` now
  returns real candidates for the `smn` and `gcdfo` sources instead of
  silently finding nothing.
- A failed or empty ontology fetch now raises instead of returning a silently
  empty index — a failed lookup is not an empty lookup.
- No version bump: this restores the existing 0.1.6 parity claim rather than
  making a new one (roadmap stream S10, PR 0).

## 0.1.6
- Aligned core user-facing behavior with metasalmon 0.1.6.
- Added the canonical `create_sdp()` workflow, safe package ownership and
  overwrite handling, `metadata/` plus `data/` layout, strict package
  validation, explicit update checks, and reviewed-package EDH rebuilds.
- Added opt-in bundle-aware semantic review with a stable 30-column assessment
  schema, role-aware defaults, strict explicit source allowlists, one bounded
  retry round, exact duplicate retry suppression, context-file parsing, and
  non-destructive provider fallback.
- Added deterministic method, constraint, role/type, dimensional, and curated
  redundancy validators. Only variable, property, entity, and unit decisions
  can be auto-prefilled, and all inferred IRIs retain the `REVIEW:` marker.
- Added structured term-gap detection from deterministic and LLM evidence,
  GCDFO request routing and template rendering, explicit submission
  confirmation, and resumable measurement-column `chat_decomposition()`.
- Updated CI to run offline without provider credentials and refreshed the
  canonical R/Python package round-trip test.
- Added a Quarto and quartodoc documentation site with workflow guides,
  grouped API reference, offline pull-request builds, and GitHub Pages
  deployment from `main`.

## 0.1.3
- Updated compatibility to align local helpers with metasalmon 0.0.13.
- Added canonical SDP CSV read/write, from-data artifact inference, semantic suggestion application, NuSEDS method crosswalks, EDH XML export, DwC-DP descriptor alias, and ontology term-request helpers.
- Fixed editable package metadata so `pip install -e .` exposes `metasalmonpy` and CLI helper modules.

## 0.1.2
- Renamed the GitHub CSV helpers to generic names: `github_raw_url()` and `read_github_csv()` (`repo` is now required unless a full URL is provided).
- Updated compatibility to align with metasalmon 0.0.5.

## 0.1.0
- Initial alignment with metasalmon 0.0.3: dictionary inference/validation, term search (OLS/NVS/BioPortal), semantics suggestions, SDP package IO.
- Added round-trip tests against metasalmon, SDP validator CLI, new term helper script, and optional term search caching (`SALMONPY_CACHE=1`).
