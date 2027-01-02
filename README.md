# Ontology Catalog

The Ontology Catalog is a public list of ontologies, kept for the National Center for Ontological Research (NCOR). For each ontology it says where the ontology's file was found, what the file states about itself, and whether the file and the files that it imports could be retrieved and read on a given day. Each listing’s page shows the latest result recorded for it.

GitHub schedules an automatic check at 05:17 UTC each day, with two more chances at 11:43 and 18:29 UTC. GitHub can delay or miss a start. Once the day’s scheduled check is complete, later starts skip it. If the catalog could not check every listing, the next start tries those still due. A server pause that prevented a request, a damaged result or a catalog fault leaves a listing due. If the catalog cannot verify its progress, it checks all listings again. A manual check runs independently.

The front page and the API index show the latest run and the latest scheduled day separately. The daily figures include practice entries. A complete day means the catalog covered every listing due that day. A server can still have refused a file, and a reader can still have left statements unread.

A listing is not an endorsement. The catalog does not score, rank, or recommend ontologies, and what a check finds never decides whether an ontology is listed. The catalog's curator can list any submission whose file arrived, and the listing's page shows what the check found.

## Add an ontology

Open the form [Add an ontology](../../issues/new?template=add-an-ontology.yml) and enter one thing: the web address at which the ontology can be retrieved. Most often this is the ontology's own IRI.

The number of the page that the form opens is your reference; keep it. The catalog answers on that page, usually within minutes, though no time is promised. The answer says what it found and gives a link to the result, and the same link shows every later check. If the address is listed already, the answer gives the link to that listing. Once the file has arrived, the curator can list the ontology from what is already there, whatever the check found: nobody enters the address a second time. A web page, an empty answer, or a transfer that broke off is no file.

The curator lists a submission with one of two labels. For an ontology that has no listing yet, the label `listed` lets the listing stand at the ontology's own IRI, where that returns the ontology, and the label `listed as entered` lets it stand at the address that was entered. The two differ where an ontology IRI returns another version than the address entered. For an ontology that has a listing already, only `listed as entered` changes where the listing stands: it moves the listing to the address entered, and the listing keeps its key and its earlier checks. If you want the catalog to check a former address again, enter that address on a new form.

The catalog keeps one listing for one ontology, and the versions of an ontology belong to its one listing. Two ontology IRIs count as the same if they are equal after three changes: `http` or `https` at the start is dropped, the host name is put in lowercase, and any `/` or `#` at the end is dropped. What the catalog reads is public as soon as a check ends: the record of each check, with the file's identifiers, its title, and its counts, is written to the branch `data` of this repository, also for a submission that is never listed.

## What the catalog does with an address

1. It asks the address, follows the redirects that the server gives, and records what was asked, what answered, when, and the SHA-256 of the bytes that arrived.
2. It decides from the bytes, not from the server's label, whether they are an ontology document, and in which syntax. It reads RDF/XML, Turtle, and OWL/XML. A file in another syntax can be listed, with no axioms read.
3. It reads what the file states about itself: its ontology IRI, its version IRI, and the files that it imports.
4. It retrieves each imported file at the address that the importing file writes, and the imports of those files, to five levels and one hundred files.
5. It reads the axioms of the file and of its imports with the OWL API, in a step that has no network.

The catalog keeps no copy of a file that it retrieves. It keeps the record of the request, the sum of the bytes, and what it read.

## How to read a result

Every result carries one of four labels.

- **Complete as read.** Both readers finished the ontology's file and its imports. The evidence says what limits remain on what they understood.
- **Incomplete as read.** The axiom reader reported some axioms, and something stayed open: a check stopped, the two readers disagreed, a statement was left unread, or an annotation property had no declaration that the reader could confirm. The result says which.
- **No request made, no file received, no complete file confirmed, no axioms read, or no axiom count.** The check gave no usable reading of the axioms. Either the catalog made no request, because the address did not meet its rules or a daily check ended before this file's turn; or no file arrived; or the catalog could not confirm that the whole file arrived; or its readers could not read the file; or the axiom reader found no axioms in it, and the evidence then shows a count of zero; or the axiom step gave no report that the catalog kept, and the count is then unknown. The result says which, and where the check stopped. The catalog's records name this outcome `refused`.
- **Catalog error.** The catalog could not produce a reliable result. This says nothing about the file.

A listing's page keeps three readings apart, each with its date.

- **The listed reading** is the check that the curator chose to show for the listing. It can be a check that stopped after the ontology's own file had arrived. Only the curator changes it; a later check never replaces it.
- **The last successful reading** is the most recent check in which every file arrived and was read, and in which the ontology's file states the listed ontology IRI, in any spelling that counts as the same, or states none where the listing has none. Where the header of the listed file could not be read, the first such check gives the name for later comparison. It can be newer or older than the listed reading, and it can carry a limit that its page names. A listing has none until a check has received and read every file.
- **The latest attempt** is the most recent check, whatever came of it.

A listing's page also shows the files that state its ontology's IRI and that the catalog has seen: in a check of the listing, in a submission, or as an import of another listing. Each is named by the ontology IRI and the version IRI that its file states, with the SHA-256 of the file, where the catalog found it, and when. A file is shown there because of what the file itself states; the catalog does not establish who made it. A file that was brought only by a submission which the curator has not decided on is left out, and the page says how many such submissions there are. The page also says what the ontology's own IRI returned at the last check of it that the saved readings hold. A version IRI states no order, so the catalog calls no version newer than another.

When a check stops, the page says where it stopped, what is known of the cause, what would resolve it, and who can act: the ontology's publisher, the person who submitted it, the curator, or the catalog's maintainers. A fault of the catalog itself is reported as the catalog's, not as the file's.

The words 'as read' mean that a statement holds of the file as the named tools read it. The evidence on each page names the tools and their versions and says what they could not establish.

## Corrections and removal

If a page states something false about an ontology, or if you publish an ontology and want its listing removed, open an issue in this repository. Say which listing and what is wrong. A listing that is withdrawn is no longer checked, and its page stays, marked as withdrawn with the reason.

## Run it yourself

The program needs Python 3.12 and the packages pinned in `requirements.txt`. Reading axioms also needs Java 21 and the ROBOT release that the workflows name and hold to its sum.

```
python -m pip install --require-hashes --no-deps -r requirements.txt
python -m ontology_catalog selftest
```

The tests use invented files and make no request to any other computer. They skip the tests of the axiom reader. Those run in the workflow `test.yml`, with Java 21 and the pinned ROBOT jar, in a step that has no network; their command stops on a machine that is connected.

To look at five example pages, run `python -m tests.preview --out build/preview` from the project's root, with a folder that does not yet exist, and open `build/preview/index.html`. The axiom reports in that preview are simulated. Real retrieval runs on Linux, in GitHub Actions.

## How the repository is laid out

- `ontology_catalog/` is the program.
- `catalog/ontologies/` holds one record for each listed ontology. A record is written when the curator lists a submission.
- The branch `data` holds what the runs write: the submissions, the readings, and each listing's history. Nobody edits it by hand.
- `.github/workflows/` holds the runs: one when a form arrives, one when the curator lists an ontology, one when the curator withdraws a listing, one each day, one that builds and publishes the pages, and one that tests the program.
- `practice/` holds two invented files, `grove.ttl` and `leaf.ttl`, which the site serves. Grove imports Leaf. Submit either at this site's own address to try the form. The catalog marks such submissions as practice and leaves their listings out of the count.

## License

The program and its documentation are under the MIT License; see `LICENSE`. Each listed ontology remains under the terms of its own publisher.

The catalog's own records are under [CC0 1.0 Universal](https://creativecommons.org/publicdomain/zero/1.0/): to the extent possible under law, all copyright and related or neighboring rights to them are waived. These records are the submissions, readings, and histories on the branch `data`, the records in `catalog/ontologies/`, and the pages and JSON documents that are built from them. The waiver covers what is the catalog's own. Words that a record quotes from an ontology's file, such as its title and its identifiers, remain its publisher's. If you use the records, please cite the Ontology Catalog of the National Center for Ontological Research; this is a request and no condition.
