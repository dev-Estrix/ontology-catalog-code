import java.io.*;
import java.nio.file.*;
import java.security.MessageDigest;
import java.util.*;
import javax.xml.XMLConstants;
import javax.xml.parsers.SAXParserFactory;
import org.xml.sax.SAXException;
import org.xml.sax.helpers.DefaultHandler;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.semanticweb.owlapi.apibinding.OWLManager;
import org.semanticweb.owlapi.io.*;
import org.semanticweb.owlapi.model.*;
import org.semanticweb.owlapi.model.parameters.Imports;
import org.semanticweb.owlapi.owlxml.parser.OWLXMLParser;
import org.semanticweb.owlapi.rdf.rdfxml.parser.RDFXMLParser;
import org.semanticweb.owlapi.rdf.turtle.parser.TurtleOntologyParser;
import org.semanticweb.owlapi.util.VersionInfo;
import static java.nio.charset.StandardCharsets.UTF_8;

/** The caller confines this process to the local files. No parser selects a URL to open. */
public final class ReadAxioms {
    private record FileInfo(Path path, String asked, String answered, String syntax, String digest) {
        static String decode(String field) {
            return new String(Base64.getDecoder().decode(field), UTF_8);
        }

        static FileInfo from(String line) {
            String[] f = line.split("\t", -1);
            if (f.length != 5) throw new IllegalArgumentException();
            return new FileInfo(Path.of(f[0]), decode(f[1]), decode(f[2]), f[3], f[4]);
        }

        byte[] verifiedBytes() throws Exception {
            if (!Files.isRegularFile(path, LinkOption.NOFOLLOW_LINKS) || Files.size(path) > 256L << 20)
                throw new IOException();
            byte[] bytes = Files.readAllBytes(path);
            byte[] hash = MessageDigest.getInstance("SHA-256").digest(bytes);
            if (!HexFormat.of().formatHex(hash).equals(digest)) throw new IOException();
            return bytes;
        }
    }

    private static final OWLOntologyLoaderConfiguration LOCAL = new OWLOntologyLoaderConfiguration() {
        @Override public boolean isIgnoredImport(IRI iri) { return true; }
    };

    private static OWLOntologyManager manager() {
        OWLOntologyManager manager = OWLManager.createOWLOntologyManager();
        manager.setOntologyLoaderConfiguration(LOCAL);
        manager.setIRIMappers(Set.of(iri -> { throw new IllegalStateException(); }));
        return manager;
    }

    private static void checkXml(byte[] bytes) throws Exception {
        SAXParserFactory factory = SAXParserFactory.newDefaultInstance();
        factory.setNamespaceAware(true);
        factory.setXIncludeAware(false);
        factory.setFeature(XMLConstants.FEATURE_SECURE_PROCESSING, true);
        factory.setFeature("http://apache.org/xml/features/disallow-doctype-decl", true);
        factory.newSAXParser().parse(new ByteArrayInputStream(bytes), new DefaultHandler());
    }

    private static Map<String,Object> report(OWLOntology ontology, OWLDocumentFormat format) {
        Map<String,Object> doc = new LinkedHashMap<>();
        OWLOntologyID id = ontology == null ? null : ontology.getOntologyID();
        doc.put("ontology_iri", id != null && id.getOntologyIRI().isPresent()
                ? id.getOntologyIRI().get().toString() : null);
        doc.put("version_iri", id != null && id.getVersionIRI().isPresent()
                ? id.getVersionIRI().get().toString() : null);
        SortedSet<String> imports = new TreeSet<>();
        if (ontology != null) {
            for (OWLImportsDeclaration d : ontology.getImportsDeclarations()) imports.add(d.getIRI().toString());
        }
        doc.put("imports", imports);
        doc.put("axioms", ontology == null ? null : ontology.getAxiomCount(Imports.EXCLUDED));
        RDFParserMetaData metadata = format != null && format.getOntologyLoaderMetaData()
                instanceof RDFParserMetaData rdf ? rdf : null;
        doc.put("unparsed", metadata == null ? null : metadata.getUnparsedTriples().size());
        doc.put("guessed", metadata == null ? null : metadata.getGuessedDeclarations().size());
        return doc;
    }

    private record Parsed(OWLOntology ontology, Map<String,Object> doc) {}

    private static Parsed read(FileInfo file, OWLOntologyManager manager) throws Exception {
        byte[] bytes = file.verifiedBytes();
        OWLParser parser = switch (file.syntax) {
            case "Turtle" -> new TurtleOntologyParser();
            case "RDF/XML" -> new RDFXMLParser();
            case "OWL/XML" -> new OWLXMLParser();
            default -> throw new IllegalArgumentException();
        };
        if (!file.syntax.equals("Turtle")) checkXml(bytes);
        IRI base = IRI.create(file.answered);
        OWLOntology ontology = manager.createOntology();
        manager.setOntologyDocumentIRI(ontology, base);
        StreamDocumentSource source = new StreamDocumentSource(new ByteArrayInputStream(bytes), base);
        OWLDocumentFormat format = parser.parse(source, ontology, LOCAL);
        manager.setOntologyFormat(ontology, format);
        return new Parsed(ontology, report(ontology, format));
    }

    private final List<FileInfo> files = new ArrayList<>();
    private final List<Map<String,Object>> documents = new ArrayList<>();
    private boolean rootAlone;
    private boolean withImports;
    private Integer closureAxioms;

    private String inspect() throws Exception {
        // The first pass uses one fresh manager per document.
        boolean failed = false;
        for (int i = 0; i < files.size(); ++i) {
            try {
                OWLOntologyManager isolated = manager();
                Parsed result = read(files.get(i), isolated);
                if (isolated.getOntologies().size() != 1) return "axiom-reader";
                documents.set(i, result.doc);
                if (i == 0) rootAlone = true;
            } catch (OWLParserException | SAXException e) {
                failed = true;
            }
        }
        if (failed) return "axiom-parse";

        // Load the supplied dependencies before the main document. Every declared
        // edge must reach its own supplied ontology in the shared manager.
        OWLOntologyManager shared = manager();
        Map<String,OWLOntology> supplied = new HashMap<>();
        List<Map<String,Object>> combined = new ArrayList<>(documents);
        for (int i = files.size() - 1; i >= 0; --i) {
            FileInfo file = files.get(i);
            Parsed result = read(file, shared);
            if (supplied.put(file.asked, result.ontology) != null) return "axiom-scope";
            for (String field : List.of("ontology_iri", "version_iri", "imports")) {
                if (!Objects.equals(result.doc.get(field), documents.get(i).get(field))) return "axiom-scope";
            }
            combined.set(i, result.doc);
        }
        OWLOntology root = supplied.get(files.get(0).asked);
        Set<OWLOntology> all = shared.getOntologies();
        if (all.size() != files.size() || !all.equals(root.getImportsClosure())) return "axiom-scope";
        for (OWLOntology ontology : all) {
            for (OWLImportsDeclaration d : ontology.getImportsDeclarations()) {
                OWLOntology actual = shared.getImportedOntology(d);
                if (actual == null || !actual.equals(supplied.get(d.getIRI().toString()))) return "axiom-scope";
            }
        }
        documents.clear();
        documents.addAll(combined);
        closureAxioms = root.getAxiomCount(Imports.INCLUDED);
        withImports = true;
        for (Map<String,Object> doc : documents) {
            if (doc.get("unparsed") instanceof Integer count && count > 0) return "axiom-unparsed";
        }
        return null;
    }

    private void run(PrintStream output) throws IOException {
        String code = "axiom-input";
        try (BufferedReader lines = new BufferedReader(new InputStreamReader(System.in, UTF_8))) {
            for (String line; (line = lines.readLine()) != null;) {
                if (files.size() == 100) throw new IllegalArgumentException();
                files.add(FileInfo.from(line));
                documents.add(report(null, null));
            }
            if (!files.isEmpty()) {
                code = "axiom-reader";
                code = inspect();
            }
        } catch (OWLOntologyAlreadyExistsException | OWLOntologyDocumentAlreadyExistsException e) {
            code = "axiom-scope";
        } catch (OWLParserException | SAXException e) {
            code = "axiom-parse";
        } catch (Exception e) {
            // The caller treats input and reader failures as faults of the service.
        }
        Map<String,Object> answer = new LinkedHashMap<>();
        answer.put("code", code);
        answer.put("owlapi_version", VersionInfo.getVersionInfo().getVersion());
        answer.put("documents", documents);
        answer.put("root_alone", rootAlone);
        answer.put("with_imports", withImports);
        answer.put("closure_axioms", closureAxioms);
        output.println(new ObjectMapper().writeValueAsString(answer));
    }

    public static void main(String[] args) throws IOException {
        PrintStream output = System.out;
        System.setOut(new PrintStream(OutputStream.nullOutputStream()));
        System.setErr(new PrintStream(OutputStream.nullOutputStream()));
        System.setProperty("javax.xml.accessExternalDTD", "");
        System.setProperty("javax.xml.accessExternalSchema", "");
        System.setProperty("javax.xml.accessExternalStylesheet", "");
        new ReadAxioms().run(output);
    }
}
