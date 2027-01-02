"""Boundary cases for the header process, submitted addresses and saved readings."""

from itertools import product
from pathlib import Path
import os
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from ontology_catalog import accept, catalog, evidence, first_reader, header, jobs, reading
from ontology_catalog.stops import explain
from tests.practice import LEAF, ROOT, Practice, turtle, ORIGIN


# Written in pieces, so that no source file holds the path of a computer.
HOME, USERS = "/" + "home/", "/" + "Users/"
OWL, RDF = "http://www.w3.org/2002/07/owl#", "http://www.w3.org/1999/02/22-rdf-syntax-ns#"


def names(count, padding=0):
    return [f"{LEAF}/{i:04}/" + "x" * padding for i in range(count)]


class Limits(TestCase):
    def test_only_the_runner_directory_is_a_hard_stop(self):
        from ontology_catalog.disclosure import check_runner, protect, WITHHELD
        folder = "/tmp/active-job"
        with patch.dict(os.environ, RUNNER_TEMP=folder):
            for value in (folder, folder + "/copy", "document " + folder + "/2"):
                with self.assertRaises(ValueError):
                    check_runner({"title": value})
            for value in (folder + "-example", "/tmp/other"):
                doc = {"title": "See " + value}
                result = protect(dict(doc, documents=[doc]))
                self.assertEqual(result["title"], WITHHELD)
                self.assertEqual(result["withheld_values"], 1)
            title = "See https://example.org/tmp/ontology"
            doc = {"title": title}
            self.assertEqual(protect(dict(doc, documents=[doc]))["title"], title)

    def test_stored_email_identifiers_are_rejected_by_both_validators(self):
        from ontology_catalog import checks
        for scheme in ("mailto", "mAiLtO", "acct", "xmpp", "sip", "SIPS", "im"):
            value = scheme + ":user@example.org"
            with self.assertRaises(header.HeaderError):
                header._iri(value)
            with self.assertRaises(ValueError):
                checks._iri(value)

    def test_identifiers_of_one_computer_are_rejected_by_both_validators(self):
        from ontology_catalog import checks
        for value in ("C:/" + "Users/a/x.owl", "d:/x.owl", "C:%5Cx.owl", "file:x", "jar:file:/C:/x.jar!/x.owl",
                      "ZIP:File:/x", "jar:C:/x.owl", "git+file:///x.owl", "jar:file:%2Fx.owl", "x:y",
                      "C:Users/a/x.owl", "c:%5CUsers%5Ca%5Cx.owl", "zip:C:" + USERS + "a/x.owl", "urn:c:" + USERS + "a",
                      "urn:c:%5CUsers%5Ca", "urn:example:file:%2Fa", "jar:nested:/C:" + USERS + "a/x.jar",
                      "jar:nested:/d:/x.jar", "vfs:" + HOME + "a/x.owl", "vfs:%252Fhome%252Fa%252Fx.owl",
                      "vscode-file://x" + USERS + "a/x.owl", "sftp://host.example.org" + HOME + "a/x.owl",
                      # A path behind a web scheme without a host, or behind a scheme that only ends like one.
                      "ftp://" + USERS + "a/x.owl", "ftp://C:" + USERS + "a/x.owl", "FTPS://" + HOME + "a/x.owl",
                      "url:https://" + HOME + "a/x.owl", "https://disk" + USERS + "a/x.owl", "ftp:x.owl", "ftps:///x",
                      "x-ftp://host.example.org" + HOME + "a/x.owl", "my.http://host.example.org" + USERS + "a/x.owl"):
            with self.subTest(value=value):
                with self.assertRaises(header.HeaderError):
                    header._iri(value)
                with self.assertRaises(ValueError):
                    checks._iri(value)
        for value in ("urn:x:y", ORIGIN + "/C:/x", ORIGIN + "/profile:/x", "tag:example.org,2026:x",
                      "urn:example:file:formats", "urn:example:File:1", "profile:x", ORIGIN + "/a#file:x",
                      "urn:example:a:b", "urn:lsid:example.org:home:42", "tag:user@example.org,2026:x",
                      "tag:example.org,2026:users/x", "doi:10.1000/182", "doi:10.1000/etc/x", "info:lc/users/x",
                      "ark:/12148/x", "ftp://ftp.example.org/var/x.owl", "FTPS://ftp.example.org" + HOME + "x",
                      ORIGIN + HOME + "x", ORIGIN + USERS + "x", "http://example.org:8080" + HOME + "x",
                      "https://example.org." + HOME + "x", "http://192.0.2.7" + HOME + "x", "http://ontology/x",
                      "url:" + ORIGIN + HOME + "x", "git+https://example.org" + USERS + "x"):
            with self.subTest(value=value):
                self.assertEqual(header._iri(value), value)
                checks._iri(value)

    def test_excerpts_withhold_paths_and_mail_addresses_but_no_web_address(self):
        from ontology_catalog.disclosure import protect, WITHHELD
        for text, hidden in (("source:/" + "home/a/x", True), ("[/tmp/x]", True), ("Trees, user@example.org", True),
                             ("user@example.org-2026", True), ("<us\u00e9r@example.xn--p1ai>", True),
                             ("\u201c" + HOME + "a\u201d", True), ("trees-" + HOME + "a", True),
                             ("(1)" + USERS + "a", True), ("/c" + USERS + "a", True), ("/D:/a", True),
                             ("\\Users\\a", True), ("C:Users\\a", True), ("caf\u00e9" + HOME + "x", False),
                             ("TCP/IP, and/or N/A", False), ("Trees /homes/", False),
                             ("https://example.org/" + HOME + "x", False), ("Fri, 02 Jan 2026 00:00:00 GMT", False),
                             ("http://example.org:80" + USERS + "x", False),
                             ("Trees @ 2026", False), ("See https://example.org/home/x", False), ("v1.0@beta", False),
                             ("See https://example.org/shapes@next.dist/x", False), ('"Trees"@en', False)):
            with self.subTest(text=text):
                doc = {"title": text}
                self.assertEqual(protect(dict(doc, documents=[doc]))["title"], WITHHELD if hidden else text)

    def test_bare_local_path_is_refused_where_the_catalog_would_record_it(self):
        base = "https://example.org/onto"
        sound = [base, base + "/v1", "leaf", "#Tree"]
        for template in (
            "@prefix o: <{0}> . <{2}> a o:Ontology ; o:versionIRI <{3}> ; o:imports <{4}> . <{5}> a o:Class .",
            '<r:RDF xmlns:r="{1}" xmlns:o="{0}"><o:Ontology r:about="{2}"><o:versionIRI r:resource="{3}"/>'
            '<o:imports r:resource="{4}"/></o:Ontology><o:Class r:about="{5}"/></r:RDF>',
            '<Ontology xmlns="{0}" ontologyIRI="{2}" versionIRI="{3}"><Import>{4}</Import>'
            '<Declaration><Class IRI="{5}"/></Declaration></Ontology>',
        ):
            def read(*names, at=base):
                body = template.format(OWL, RDF, *names).encode()
                return header.read_header(first_reader._Source(body), at, asked=at)["imports"]

            for path in (USERS + "a/x.owl", HOME + "a/x.owl", "/C:" + USERS + "a/x.owl", "/" + USERS + "a/x.owl",
                         "file%3A//" + USERS + "a/x.owl", "%2Fhome%2Fa%2Fx.owl", "/mnt/c" + USERS + "a/x.owl",
                         "/Volumes/d" + USERS + "a/x.owl", "../.." + USERS + "a/x.owl", "/D:/x.owl", "file%3A/x.owl",
                         "file%3Ax.owl", "/file:x.owl",
                         "./.." + HOME + "a/x.owl", "../../c" + USERS + "a/x.owl", "../../C:" + USERS + "a/x.owl",
                         # Other places for the folder of a computer's people, and steps that lead there.
                         "/export" + HOME + "a/x.owl", "/var" + HOME + "a/x.owl", "/cygdrive/c" + USERS + "a/x.owl",
                         "/mnt/data" + HOME + "a/x.owl", "/media/a/disk" + HOME + "x.owl",
                         "/System/Volumes/Data" + USERS + "a/x.owl", "onto/../../.." + HOME + "a/x.owl",
                         HOME + "a/onto/../x.owl", "./C:" + USERS + "a/x.owl", "onto/file:/" + USERS + "a/x.owl"):
                for place in range(3):
                    with self.subTest(template=template[:9], path=path, place=place):
                        with self.assertRaises(header.HeaderError) as stop:
                            read(*sound[:place], path, *sound[place + 1:])
                        self.assertEqual(stop.exception.code, "local-reference")
                # A class need not stop the header. Suppress this file's axiom examples instead.
                self.assertEqual(read(*sound[:3], path), ["https://example.org/leaf"])
            # A full web address stays. So does a short one on a site that has this folder itself.
            full, own = "https://example.org" + USERS + "x", "https://example.org" + HOME + "onto"
            self.assertEqual(read(*sound[:2], full, "#Tree"), [full])
            self.assertEqual(read(own, own + "/v1", HOME + "x", "#Tree", at=own), ["https://example.org" + HOME + "x"])
            deep = "https://example.org/pub" + HOME + "onto"
            self.assertEqual(read(deep, deep + "/v1", "x/home/y", "#Tree", at=deep), [deep[:-4] + "x/home/y"])
            self.assertEqual(read(deep, deep + "/v1", "../home/x", "#Tree", at=deep), [deep[:-4] + "x"])
            # A disk is none of its folders. The same folder in the same place is.
            with self.assertRaises(header.HeaderError):
                read(own, own + "/v1", "/mnt/c" + HOME + "x", "#Tree", at=own)
            disk = "https://example.org/mnt/c" + HOME + "onto"
            self.assertEqual(read(disk, disk + "/v1", "/mnt/c" + HOME + "x", "#Tree", at=disk), [disk[:-4] + "x"])
            # The same word elsewhere is no folder, or a folder beside the file, or one of another site.
            for name in ("homes/x", "x/home", "x#a" + HOME + "b", "home/core.ttl", "Users/a/x", "onto/home/a/x",
                         "wiki/File:Tree.owl"):
                self.assertEqual(read(*sound[:2], name, "#Tree"), ["https://example.org/" + name])
            for name in ("/x#a" + HOME + "b", "/wiki/File:Tree.owl", "/homes/x"):
                self.assertEqual(read(*sound[:2], name, "#Tree"), ["https://example.org" + name])
            self.assertEqual(read(*sound[:2], "./home/x", "#Tree"), ["https://example.org" + HOME + "x"])
            self.assertEqual(read(*sound[:2], "//files.example.org" + HOME + "x", "#Tree"),
                             ["https://files.example.org" + HOME + "x"])

    def test_header_flags_local_names_outside_the_header_without_recording_them(self):
        for template in (
            '@prefix o: <{0}> . <{2}> a o:Ontology . <{3}> a o:Class .',
            '@prefix o: <{0}> . @base <{3}> . <#Tree> a o:Class .',
            '<r:RDF xmlns:r="{1}" xmlns:o="{0}"><o:Ontology r:about="{2}"/><o:Class r:about="{3}"/></r:RDF>',
            '<Ontology xmlns="{0}" ontologyIRI="{2}"><Annotation><AnnotationProperty IRI="{3}"/>'
            '<Literal>Tree</Literal></Annotation></Ontology>',
        ):
            # XML lets a name begin with blanks, and a reader may leave them out.
            for prefix, lead in product(("", ORIGIN), ("", " ", "&#10;\t")[:1 if template.startswith("@") else 3]):
                with self.subTest(template=template[:20], prefix=prefix, lead=lead):
                    path = lead + prefix + USERS + "sample/tree.owl"
                    body = template.format(OWL, RDF, ROOT, path).encode()
                    row = header.read_header(first_reader._Source(body), ROOT)
                    self.assertIs(row.get("local_names", False), not prefix)
                    self.assertNotIn("sample", catalog.encode(row))
        # A blank further in does not hide the base of an OWL/XML file either.
        for base in (USERS + "sample/My trees.owl", " " + USERS + "sample/a", USERS + "sample/a#b c",
                     USERS.replace("s", "s&#10;", 1) + "sample/a"):
            with self.subTest(base=base):
                body = f'<Ontology xmlns="{OWL}" xml:base="{base}" ontologyIRI="{ROOT}"/>'.encode()
                self.assertTrue(header.read_header(first_reader._Source(body), ROOT)["local_names"])

    def test_blank_inside_a_path_does_not_hide_it(self):
        """RDFLib drops a line end from a name, and the blanks before it."""
        for lead, path in product(("", " ", "&#9;"), (USERS, USERS.replace("s", "s&#10;", 1))):
            for body in (f'<o:Ontology r:about="{lead}{path}sample/a"/>',
                         f'<o:Ontology r:about="{ROOT}"><o:versionIRI r:resource="{lead}{path}sample/a"/></o:Ontology>',
                         f'<o:Ontology r:about="{ROOT}"><o:imports r:resource="{lead}{path}sample/a"/></o:Ontology>',
                         f'<o:Ontology xml:base="{lead}{path}sample/a" r:about=""/>'):
                with self.subTest(lead=lead, path=path, body=body):
                    raw = f'<r:RDF xmlns:r="{RDF}" xmlns:o="{OWL}">{body}</r:RDF>'.encode()
                    with self.assertRaises(header.HeaderError) as caught:
                        header.read_header(first_reader._Source(raw), ROOT)
                    self.assertEqual(caught.exception.code, "local-reference")

    def test_long_way_up_takes_no_long_time(self):
        """Each step was once a copy of all the rest. The reader of a header has thirty seconds."""
        self.source.routes[ROOT] = 200, (f'<Ontology xmlns="{OWL}" xml:base="urn:example:a" ontologyIRI="{ROOT}">'
                                         f'<Prefix name="x" IRI="{"../" * 1_500_000}"/></Ontology>').encode()
        self.assertIsNone(reading.inspect(ROOT, self.source)["stop"])

    def test_declared_base_that_is_a_local_path_excuses_no_name(self):
        """The names would look like web addresses, with the folder of a person's computer inside."""
        turtle_file = "@prefix o: <{0}> . @base <{2}> . <{3}> a o:Ontology ; o:versionIRI <{4}> ; o:imports <{5}> ."
        prefix = "@prefix o: <{0}> . @prefix u: <{2}> . {3} a o:Ontology ; o:versionIRI {4} ; o:imports {5} ."
        rdf = ('<r:RDF xmlns:r="{1}" xmlns:o="{0}" xml:base="{2}"><o:Ontology r:about="{3}">'
               '<o:versionIRI r:resource="{4}"/><o:imports r:resource="{5}"/></o:Ontology></r:RDF>')
        owl = '<Ontology xmlns="{0}" xml:base="{2}" ontologyIRI="{3}" versionIRI="{4}"><Import>{5}</Import></Ontology>'
        inner = ('<Ontology xmlns="{0}" ontologyIRI="{3}" versionIRI="{4}">'
                 '<Import xml:base="{2}">{5}</Import></Ontology>')
        nested = ('<r:RDF xmlns:r="{1}" xmlns:o="{0}" xml:base="{2}"><o:Ontology r:about="{3}" xml:base="tree/">'
                  '<o:versionIRI r:resource="{4}"/><o:imports r:resource="{5}"/></o:Ontology></r:RDF>')
        at = "https://example.org/onto"
        full = [at, "https://example.org/v1", "https://example.org/b"]

        def read(template, base, names):
            if template is prefix:
                names = [f"<{name}>" if ":" in name else "u:" + name for name in names]
            body = template.format(OWL, RDF, base, *names).encode()
            row = header.read_header(first_reader._Source(body), at, asked=at)
            return [row["ontology_iri"], row["version_iri"], *row["imports"]]

        for template in (turtle_file, prefix, rdf, owl, inner, nested):
            for base in (USERS + "a/onto/", "../.." + HOME + "a/", "/C:/onto/"):
                for place in range(2 if template is inner else 0, 3):
                    with self.subTest(template=template[:60], base=base, place=place):
                        names = [*full[:place], "leaf", *full[place + 1:]]
                        with self.assertRaises(header.HeaderError) as stop:
                            read(template, base, names)
                        self.assertEqual(stop.exception.code, "local-reference")
                # Without a name that rests on it, such a base does no harm.
                self.assertEqual(read(template, base, full), full)
            # The address that answered decides whose folder it is, and not a base that the file declares.
            if template is not prefix:
                with self.assertRaises(header.HeaderError):
                    read(template, "https://files.example.org" + USERS + "a/", [*full[:2], USERS + "b/x"])
            # A base on the web may have any folder, and so may a plain relative one.
            for base in ("https://files.example.org" + USERS + "a/", "home/a/"):
                step = "tree/" if template is nested else ""
                self.assertEqual(read(template, base, [*full[:2], "leaf"])[2],
                                 (base if ":" in base else "https://example.org/" + base) + step + "leaf")

    def test_local_path_has_a_stop_of_its_own_that_can_be_recorded(self):
        self.source.routes[ROOT] = 200, turtle(ROOT, [USERS + "a/x.owl"])
        result = reading.inspect(ROOT, self.source)
        self.check_stop(result, "local-reference")
        self.assertIn("write the full address", result["stop"]["remedy"])
        self.assertEqual(self.source.asked, [ROOT])

    def test_xml_declaration_behind_an_empty_line_has_its_own_stop(self):
        body = f'\n<?xml version="1.0"?>\n<o:Ontology xmlns:o="{OWL}" xmlns:r="{RDF}" r:about="leaf"/>'
        for raw, code in ((body.encode(), "xml-declaration"), (body.lstrip()[:30].encode(), "parse-failed"),
                          (b"<!-- a leaf -->\n<leaf", "parse-failed")):
            with self.assertRaises(header.HeaderError) as stop:
                header.read_header(first_reader._Source(raw), ROOT, asked=ROOT)
            self.assertEqual(stop.exception.code, code)

    def test_direct_command_cannot_evade_the_hosted_plan(self):
        from ontology_catalog.__main__ import parse, run
        options = parse(["intake", "--number", "1", "--address", ROOT, "--data", str(self.data)])
        with patch.dict(os.environ, GITHUB_ACTIONS="true", GITHUB_REPOSITORY="example/site"):
            code, reply = run(options, None)
        self.assertEqual(code, 1)
        self.assertEqual(reply["error"], "use-plan-fetch-isolated-read-and-accept")
        self.assertFalse(catalog.submissions(self.data))

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        self.source = Practice()

    def check_stop(self, result, code):
        self.assertEqual(result["outcome"], "refused")
        self.assertEqual(result["stop"]["code"], code)
        self.assertIsNone(result["fingerprint"])
        self.assertEqual(evidence.validate(result, ROOT), result)

    def test_refused_addresses_never_reach_the_transport_or_record(self):
        suffixes = ("?hidden=value", "#hidden value", "#hidden\nvalue",
                    "#hidden#again", "#hidden%zz", "#hidden" + "x" * 2000)
        for number, suffix in enumerate(suffixes, 1):
            with self.subTest(number=number):
                address = ROOT + suffix
                code = "address-query" if suffix.startswith("?") else "address-not-accepted"
                item, = jobs.intake_plan(self.data, number, address)["items"]
                self.assertEqual(item["stop"], code)
                self.assertIsNone(item["address"])
                row = catalog.intake(number, address, self.data, self.source)
                self.assertIsNone(row["address"])
                self.assertEqual(row["latest"]["stop"]["code"], code)
                self.assertNotIn("hidden", catalog.encode(catalog.submissions(self.data)[number]))
        self.assertEqual(self.source.asked, [])

    def test_unencodable_label_still_has_a_saved_result(self):
        body = turtle(ROOT) + br'<> <http://www.w3.org/2000/01/rdf-schema#label> "x\uD800" .'
        self.source.routes[ROOT] = 200, body
        row = catalog.intake(1, ROOT, self.data, self.source)
        self.assertEqual(catalog.submissions(self.data)[1], row)
        self.check_stop(row["latest"], "header-limit")

    def test_deep_import_preserves_root_and_later_evidence(self):
        later = LEAF + "/next"
        last = LEAF + "/third"
        self.source.routes[ROOT] = 200, turtle(ROOT, [LEAF, later, last])
        self.source.routes[LEAF] = 200, b"<s> <p> " + b"[ <p> " * 600 + b"<o>" + b" ]" * 600 + b" ."
        self.source.routes[last] = 200, turtle(last)
        result = reading.inspect(ROOT, self.source)
        self.check_stop(result, "header-depth")
        self.assertEqual(self.source.asked, [ROOT, LEAF, later, last])
        root, nested, absent, final = result["documents"]
        self.assertEqual(root["ontology_iri"], ROOT)
        self.assertEqual(nested["stop"]["code"], "header-depth")
        self.assertEqual(absent["stop"]["code"], "status-not-200")
        self.assertEqual(final["ontology_iri"], last)

    def test_header_size_stops_before_following_any_import(self):
        huge = turtle(ROOT) + b"".join(f"<{iri}> a owl:Ontology .\n".encode() for iri in names(1025))
        for body in (huge, turtle(ROOT, names(1025)), turtle(ROOT, names(60, 1100)),
                     turtle(ROOT, [LEAF.ljust(2001, "x")]),
                     turtle(ROOT, [LEAF + "#fragment?" + "x" * 2001])):
            with self.subTest(size=len(body)):
                source = Practice()
                source.routes[ROOT] = 200, body
                result = reading.inspect(ROOT, source)
                self.check_stop(result, "header-limit")
                self.assertEqual(source.asked, [ROOT])
                self.assertEqual(result["imports"], [])
                self.assertEqual(result["other_headers"], [])

    def test_scope_budget_is_checked_before_transfer(self):
        for field, code in (("remaining", "scope-bytes"), ("deadline", "scope-time")):
            with self.subTest(code=code):
                budget = reading.Budget()
                setattr(budget, field, 0)
                result = reading.collect(ROOT, self.data, self.source, budget)
                self.check_stop(result, code)
                self.assertIn("before requesting the main file", result["stop"]["where"])
                self.assertEqual(self.source.asked, [])

    def test_scope_counts_distinct_requested_documents(self):
        self.source.routes[ROOT] = 200, turtle(ROOT, names(100))
        result = reading.inspect(ROOT, self.source)
        self.check_stop(result, "import-limit")
        self.assertIn(f"listing the imports of the main file ({ROOT})", result["stop"]["where"])
        self.assertEqual(evidence.validate(result, ROOT, stored=False), result)
        old = dict(result, stop=explain("import-limit", imported=True))
        self.assertEqual(evidence.validate(old, ROOT), old)
        self.assertEqual(evidence.public_reading(old, ROOT), old)
        self.assertEqual(evidence.report_location(old, addresses=True), result["stop"]["where"])
        with self.assertRaises(ValueError):
            evidence.validate(old, ROOT, stored=False)
        self.assertEqual(self.source.asked, [ROOT])
        self.assertEqual(len(result["imports"]), 100)
        root, = result["documents"]
        for count in (1, 99):
            shortened = dict(root, imports=names(count))
            altered = reading.reading([shortened], stop=result["stop"], reader=evidence.HEADER)
            with self.assertRaises(ValueError):
                evidence.validate(altered, ROOT)

    def test_reader_limits_also_apply_to_reconstructed_results(self):
        self.source.routes[ROOT] = 200, turtle(ROOT)
        root, = reading.inspect(ROOT, self.source)["documents"]
        for field, values in (("imports", names(1025)), ("other_headers", names(1025)),
                              ("other_headers", names(60, 1100))):
            with self.subTest(field=field, size=len(values)):
                stop = explain("import-limit", imported=True) if field == "imports" else None
                document = dict(root, **{field: values})
                altered = reading.reading([document], stop=stop, reader=evidence.HEADER)
                with self.assertRaises(ValueError):
                    evidence.validate(altered, ROOT, headers_allowed=True)

    def test_accept_rejects_a_future_check_time(self):
        self.source.routes.pop(LEAF)
        result = reading.inspect(ROOT, self.source)
        start = result["documents"][0]["started"]
        self.assertEqual(accept._checked(result, ROOT, start), result)
        future = dict(result, checked_at="2099-02-01T14:10:00Z")
        with self.assertRaises(ValueError):
            accept._checked(future, ROOT, start)
