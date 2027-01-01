# The data branch

The runs of the Ontology Catalog write this branch: one record for each submission, the readings of each listed ontology, each listing's history, and the record of the last check. Nobody edits these records by hand.

- `submissions/<number>.json`: one submission, with its latest reading.
- `readings/<key>/listed.json`: the check that the curator chose to show for a listing. It can be a check that stopped after the ontology's own file had arrived.
- `readings/<key>/last-successful.json`: the most recent reading in which every document arrived, both readers read each, and the file states the listed ontology IRI, in any spelling that counts as the same, or states none where the listing has none. Where the header of the listed file could not be read, the first such reading gives the name for later comparison. A listing has none until a check has received and read every file.
- `readings/<key>/latest.json`: the most recent check, whatever came of it.
- `history/<key>.jsonl`: one line for each check of a listing.
- `runs/latest.json`: when the last check ran and what it counted.
- `runs/waits/`: one file for each answer in which a server asked the catalog to wait while a listed ontology was checked, with the host, the time of the answer, and the seconds. A host can have several.
- `runs/submission-waits/`: the same for an answer that an unlisted submission met. Such a pause holds back other submissions at that host for an hour at most, and no check of a listing.

A file under either folder is removed two weeks after its pause ended.

The records on this branch are under [CC0 1.0 Universal](https://creativecommons.org/publicdomain/zero/1.0/): to the extent possible under law, all copyright and related or neighboring rights to them are waived. Words that a record quotes from an ontology's file, such as its title and its identifiers, remain its publisher's, and each ontology remains under the terms of its own publisher.

The program, the tests, and the records of the listings are on the branch `main`.
