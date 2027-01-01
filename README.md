# The data branch

The runs of the Ontology Catalog write this branch: one record for each submission, the readings of each listed ontology, each listing's history, and the record of the last check. Nobody edits it by hand.

- `submissions/<number>.json`: one submission, with its latest reading.
- `readings/<key>/listed.json`: the reading on which a listing rests.
- `readings/<key>/last-successful.json`: the most recent reading in which every document arrived, both readers read each, and the file states the listed ontology IRI, or states none where the listing has none.
- `readings/<key>/latest.json`: the most recent check, whatever came of it.
- `history/<key>.jsonl`: one line for each check of a listing.
- `runs/latest.json`: when the last check ran and what it counted.
- `runs/waits/`: one file for each host that asked the catalog to wait, with the time until which it waits.

The program, the tests, and the records of the listings are on the branch `main`.
