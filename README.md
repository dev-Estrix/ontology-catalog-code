# The data branch

The runs of the Ontology Catalog write this branch: one record for each submission, the readings of each listed ontology, each listing's history, and the record of the last check. Nobody edits these records by hand.

- `submissions/<number>.json`: one submission, with its latest reading.
- `readings/<key>/listed.json`: the reading on which a listing rests.
- `readings/<key>/last-successful.json`: the most recent reading in which every document arrived, both readers read each, and the file states the listed ontology IRI, or states none where the listing has none.
- `readings/<key>/latest.json`: the most recent check, whatever came of it.
- `history/<key>.jsonl`: one line for each check of a listing.
- `runs/latest.json`: when the last check ran and what it counted.
- `runs/waits/`: one file for each answer in which a server asked the catalog to wait while a listed ontology was checked, with the host, the time of the answer, and the seconds. A host can have several.
- `runs/submission-waits/`: the same for an answer that an unlisted submission met. Such a pause holds back other submissions at that host for an hour at most, and no check of a listing.

A file under either folder is removed two weeks after its pause ended.

The program, the tests, and the records of the listings are on the branch `main`.
