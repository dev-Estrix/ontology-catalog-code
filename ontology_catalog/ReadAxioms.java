import java.io.*;
import java.nio.file.*;
import java.net.URI;
import java.nio.ByteBuffer;
import java.nio.charset.Charset;
import java.security.MessageDigest;
import java.util.*;
import javax.xml.XMLConstants;
import javax.xml.parsers.SAXParserFactory;
import org.xml.sax.InputSource;
import org.xml.sax.SAXException;
import org.xml.sax.ext.DefaultHandler2;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.eclipse.rdf4j.rio.RDFParser;
import org.eclipse.rdf4j.rio.helpers.BasicParserSettings;
import org.semanticweb.owlapi.apibinding.OWLManager;
import org.semanticweb.owlapi.formats.RioTurtleDocumentFormatFactory;
import org.semanticweb.owlapi.io.*;
import org.semanticweb.owlapi.model.*;
import org.semanticweb.owlapi.model.parameters.Imports;
import org.semanticweb.owlapi.owlxml.parser.OWLXMLParser;
import org.semanticweb.owlapi.rdf.rdfxml.parser.RDFXMLParser;
import org.semanticweb.owlapi.rio.RioParserImpl;
import org.semanticweb.owlapi.util.OWLObjectVisitorAdapter;
import org.semanticweb.owlapi.util.OWLObjectWalker;
import org.semanticweb.owlapi.util.VersionInfo;
import org.semanticweb.owlapi.vocab.OWLRDFVocabulary;
import static java.nio.charset.StandardCharsets.UTF_8;

/** The caller confines this process to the local files. No parser selects a URL to open. */
public final class ReadAxioms {
    private record FileInfo(Path path, String asked, String answered, String syntax, String digest, Charset encoding) {
        static String decode(String field) {
            return new String(Base64.getDecoder().decode(field), UTF_8);
        }

        static FileInfo from(String line) {
            String[] f = line.split("\t", -1);
            if (f.length != 6) throw new IllegalArgumentException();
            return new FileInfo(Path.of(f[0]), request(decode(f[1])), request(decode(f[2])), f[3], f[4],
                                Charset.forName(f[5]));
        }

        /** The file's text in UTF-8, as the header reader read it. */
        byte[] verifiedBytes() throws Exception {
            if (!Files.isRegularFile(path, LinkOption.NOFOLLOW_LINKS) || Files.size(path) > 256L << 20)
                throw new IOException();
            byte[] bytes = Files.readAllBytes(path);
            byte[] hash = MessageDigest.getInstance("SHA-256").digest(bytes);
            if (!HexFormat.of().formatHex(hash).equals(digest)) throw new IOException();
            if (encoding.equals(UTF_8)) return bytes;
            return encoding.newDecoder().decode(ByteBuffer.wrap(bytes)).toString().getBytes(UTF_8);
        }
    }

    private static final OWLOntologyLoaderConfiguration LOCAL = new OWLOntologyLoaderConfiguration() {
        @Override public boolean isIgnoredImport(IRI iri) { return true; }
    };

    // No parser may ask for an address. If one does, that is a fault of this program. An Error ends the process without
    // a report, and the caller takes that for a fault of the service, while an exception counts as a stop of the file.
    private static OWLOntologyManager manager() {
        OWLOntologyManager manager = OWLManager.createOWLOntologyManager();
        manager.setOntologyLoaderConfiguration(LOCAL);
        manager.setIRIMappers(Set.of(iri -> { throw new AssertionError(); }));
        return manager;
    }

    /** Imports are resolved exclusively by their requested document addresses.
     * No loading, including a second load with syntax autodetection, is permitted. */
    private static final class SuppliedManager extends uk.ac.manchester.cs.owl.owlapi.OWLOntologyManagerImpl {
        private final Map<String,OWLOntology> copies = new HashMap<>();

        SuppliedManager() {
            super(OWLManager.getOWLDataFactory(), new java.util.concurrent.locks.ReentrantReadWriteLock());
            OWLManager.createOWLOntologyManager().getOntologyFactories().forEach(getOntologyFactories()::add);
            setIRIMappers(Set.of(iri -> { throw new AssertionError(); }));
            setOntologyLoaderConfiguration(new OWLOntologyLoaderConfiguration() {
                @Override public boolean isIgnoredImport(IRI iri) {
                    OWLOntology dependency = copies.get(request(iri.toString()));
                    return dependency == null;
                }
                @Override public MissingOntologyHeaderStrategy getMissingOntologyHeaderStrategy() {
                    return MissingOntologyHeaderStrategy.IMPORT_GRAPH;
                }
            });
        }

        @Override public void makeLoadImportRequest(OWLImportsDeclaration edge) {}
        @Override public void makeLoadImportRequest(OWLImportsDeclaration edge, OWLOntologyLoaderConfiguration cfg) {}
        @Override public OWLOntology getImportedOntology(OWLImportsDeclaration edge) {
            return copies.get(request(edge.getIRI().toString()));
        }
        void addCopy(String address, OWLOntology value) {
            if (copies.put(address, value) != null) throw new IllegalArgumentException();
            resetImportsClosureCache();
        }
    }

    private static String request(String iri) {
        int hash = iri.indexOf('#');
        return hash < 0 ? iri : iri.substring(0, hash);
    }

    /** The parser that ROBOT itself uses for Turtle. It would refuse a whole file for one ill-formed name in it.
     * Here such a name stays as it is written, and the rest of the file is read. */
    private static final class Turtle extends RioParserImpl {
        private static final long serialVersionUID = 1L;

        Turtle() { super(new RioTurtleDocumentFormatFactory()); }

        @Override protected void addParametersIfPresent(OWLOntologyDocumentSource source, RDFParser parser) {
            parser.getParserConfig().set(BasicParserSettings.VERIFY_URI_SYNTAX, false);
        }
    }

    private static final class XmlLimit extends SAXException {
        private static final long serialVersionUID = 1L;
    }

    private static final class ExternalXml extends SAXException {
        private static final long serialVersionUID = 1L;
    }

    /** Reject external declarations, including unused ones, before handing bytes to OWL API. */
    private static final class XmlGuard extends DefaultHandler2 {
        @Override public void startDTD(String name, String pub, String sys) throws SAXException {
            if (pub != null || sys != null) throw new ExternalXml();
        }
        @Override public void externalEntityDecl(String name, String pub, String sys) throws SAXException {
            throw new ExternalXml();
        }
        @Override public void unparsedEntityDecl(String name, String pub, String sys, String kind) throws SAXException {
            throw new ExternalXml();
        }
        @Override public void notationDecl(String name, String pub, String sys) throws SAXException {
            throw new ExternalXml();
        }
        @Override public void internalEntityDecl(String name, String value) throws SAXException {
            if (name.startsWith("%") || value.indexOf('<') >= 0) throw new XmlLimit();
        }
        @Override public org.xml.sax.InputSource resolveEntity(String pub, String sys) throws SAXException {
            throw new ExternalXml();
        }
        @Override public org.xml.sax.InputSource resolveEntity(String name, String pub, String base, String sys)
                throws SAXException {
            throw new ExternalXml();
        }
    }

    private static void checkXml(byte[] bytes) throws Exception {
        SAXParserFactory factory = SAXParserFactory.newDefaultInstance();
        factory.setNamespaceAware(true);
        factory.setXIncludeAware(false);
        factory.setFeature(XMLConstants.FEATURE_SECURE_PROCESSING, true);
        factory.setFeature("http://xml.org/sax/features/external-general-entities", false);
        factory.setFeature("http://xml.org/sax/features/external-parameter-entities", false);
        factory.setFeature("http://apache.org/xml/features/nonvalidating/load-external-dtd", false);
        var parser = factory.newSAXParser();
        XmlGuard guard = new XmlGuard();
        parser.setProperty(XMLConstants.ACCESS_EXTERNAL_DTD, "");
        parser.setProperty(XMLConstants.ACCESS_EXTERNAL_SCHEMA, "");
        parser.setProperty("http://xml.org/sax/properties/declaration-handler", guard);
        parser.setProperty("http://xml.org/sax/properties/lexical-handler", guard);
        var source = new InputSource(new ByteArrayInputStream(bytes));
        source.setEncoding("UTF-8");
        try {
            parser.parse(source, guard);
        } catch (SAXException e) {
            String line = e.getMessage();
            if (line != null && line.startsWith("JAXP000100")) throw new XmlLimit();
            throw e;
        }
    }

    private static final class Names extends OWLObjectVisitorAdapter {
        private final Set<String> local = new HashSet<>();

        private String name(IRI iri) {
            String value = iri.toString();
            if (!value.regionMatches(true, 0, "file:", 0, 5)) return value;
            local.add(value);
            return null;
        }

        @Override public void visit(IRI iri) { name(iri); }
        @Override public void visit(SWRLVariable variable) { name(variable.getIRI()); }
        @Override public void visit(SWRLBuiltInAtom atom) { name(atom.getPredicate()); }

        private String header(IRI iri, FileInfo file) {
            if (iri == null) return null;
            String value = iri.toString();
            if (!value.regionMatches(true, 0, "file:", 0, 5)) return value;
            // A reader may have based an empty reference on the temporary copy.
            // Only translate that exact base. Never publish a local path.
            String base = request(value);
            try {
                if (URI.create(base).equals(file.path.toUri()))
                    return file.answered + value.substring(base.length());
            } catch (IllegalArgumentException ignored) {
                // Treat an ill-formed local name just like any other withheld name.
            }
            return name(iri);
        }

        private String example(IRI iri) {
            String value = name(iri);
            if (value == null || value.toLowerCase(Locale.ROOT).contains("file:")) return "[local name omitted]";
            // Half of a sign cannot be written into any record.
            if (value.codePoints().anyMatch(c -> Character.getType(c) == Character.SURROGATE)) return "[name omitted]";
            try {
                URI uri = URI.create(value);
                if (!uri.isAbsolute() || uri.getRawUserInfo() != null || uri.getRawQuery() != null
                        || uri.getScheme().equalsIgnoreCase("mailto")) return "[name omitted]";
            } catch (IllegalArgumentException invalid) {
                return "[name omitted]";
            }
            return "<" + value + ">";
        }

        private String term(RDFNode node) {
            if (node instanceof RDFLiteral literal) {
                if (literal.getDatatype() != null) name(literal.getDatatype());
                return "[literal omitted]";
            }
            return node.isAnonymous() ? "[blank node]" : example(node.getIRI());
        }
    }

    /** Keep a bounded, deterministic sample even if the parser returns an unordered set. */
    private static void sample(List<String> lines, String line) {
        if (line.length() > 512) {
            int end = Character.isHighSurrogate(line.charAt(510)) ? 510 : 511;
            line = line.substring(0, end) + "…";
        }
        int at = Collections.binarySearch(lines, line);
        lines.add(at < 0 ? -1 - at : at, line);
        if (lines.size() > 20) lines.remove(20);
    }

    private static Map<String,Object> report(OWLOntology ontology, OWLDocumentFormat format, FileInfo file) {
        Map<String,Object> doc = new LinkedHashMap<>();
        Names names = new Names();
        OWLOntologyID id = ontology == null ? null : ontology.getOntologyID();
        doc.put("ontology_iri", id == null ? null : names.header(id.getOntologyIRI().orNull(), file));
        doc.put("version_iri", id == null ? null : names.header(id.getVersionIRI().orNull(), file));
        SortedSet<String> imports = new TreeSet<>();
        if (ontology != null) {
            for (OWLImportsDeclaration d : ontology.getImportsDeclarations()) {
                String iri = names.name(d.getIRI());
                if (iri != null) imports.add(iri);
            }
            ontology.getSignature(Imports.EXCLUDED).forEach(e -> names.name(e.getIRI()));
            new OWLObjectWalker<>(Set.of(ontology)).walkStructure(names);
        }
        doc.put("imports", imports);
        doc.put("axioms", ontology == null ? null : ontology.getAxiomCount(Imports.EXCLUDED));
        doc.put("logical_axioms", ontology == null ? null : ontology.getLogicalAxiomCount(Imports.EXCLUDED));
        RDFParserMetaData metadata = format != null && !file.syntax.equals("OWL/XML") && format.getOntologyLoaderMetaData()
                instanceof RDFParserMetaData rdf ? rdf : null;
        List<String> unparsed = new ArrayList<>();
        List<String> guessed = new ArrayList<>();
        int annotations = 0;
        if (metadata != null) {
            for (RDFTriple t : metadata.getUnparsedTriples()) {
                sample(unparsed, names.term(t.getSubject()) + " " + names.term(t.getPredicate())
                        + " " + names.term(t.getObject()));
            }
            for (var guess : metadata.getGuessedDeclarations().entries()) {
                Class<?> type = guess.getValue();
                if (OWLAnnotationProperty.class.isAssignableFrom(type)) ++annotations;
                sample(guessed, names.example(guess.getKey()) + " as " + type.getSimpleName());
            }
        }
        doc.put("unparsed", metadata == null ? null : metadata.getUnparsedTriples().size());
        doc.put("guessed", metadata == null ? null : metadata.getGuessedDeclarations().size());
        doc.put("guessed_annotations", metadata == null ? null : annotations);
        doc.put("unparsed_examples", unparsed);
        doc.put("guessed_examples", guessed);
        doc.put("undeclared_annotations", null);
        doc.put("undeclared_examples", List.of());
        doc.put("file_names", ontology == null ? null : names.local.size());
        return doc;
    }

    /** Check actual axiom signatures only after every import has been linked.
     * Keep this separate from the guesses reported by the RDF reader. */
    private static void checkAnnotations(OWLOntology ontology,
                                         OWLDocumentFormat format, Map<String,Object> doc) {
        Set<IRI> used = new HashSet<>();
        Set<OWLAnnotationProperty> properties = new HashSet<>();
        for (OWLAxiom axiom : ontology.getAxioms(Imports.EXCLUDED))
            properties.addAll(axiom.getAnnotationPropertiesInSignature());
        for (OWLAnnotation annotation : ontology.getAnnotations()) {
            properties.add(annotation.getProperty());
            properties.addAll(annotation.getAnnotationPropertiesInSignature());
        }
        for (OWLAnnotationProperty property : properties) {
            IRI iri = property.getIRI();
            if (!property.isBuiltIn() && !OWLRDFVocabulary.BUILT_IN_ANNOTATION_PROPERTY_IRIS.contains(iri)
                    && !ontology.isDeclared(property, Imports.INCLUDED)) used.add(iri);
        }
        if (format.getOntologyLoaderMetaData() instanceof RDFParserMetaData metadata) {
            for (var guess : metadata.getGuessedDeclarations().entries()) {
                if (OWLAnnotationProperty.class.isAssignableFrom(guess.getValue())) used.remove(guess.getKey());
            }
        }
        Names names = new Names();
        List<String> examples = new ArrayList<>();
        for (IRI iri : used) sample(examples, names.example(iri));
        doc.put("undeclared_annotations", used.size());
        doc.put("undeclared_examples", examples);
    }

    private record Parsed(OWLOntology ontology, Map<String,Object> doc) {}

    private Parsed read(int index, OWLOntologyManager manager) throws Exception {
        FileInfo file = files.get(index);
        byte[] bytes = file.verifiedBytes();
        OWLParser parser = switch (file.syntax) {
            case "Turtle" -> new Turtle();
            case "RDF/XML" -> new RDFXMLParser();
            case "OWL/XML" -> new OWLXMLParser();
            default -> throw new IllegalArgumentException();
        };
        if (!file.syntax.equals("Turtle")) {
            try {
                checkXml(bytes);
            } catch (ExternalXml | XmlLimit e) {
                xmlStopIndex = index;
                throw e;
            }
        }
        IRI base = IRI.create(file.answered);
        OWLOntology ontology = manager.createOntology();
        manager.setOntologyDocumentIRI(ontology, base);
        StreamDocumentSource source = new StreamDocumentSource(new ByteArrayInputStream(bytes), base);
        OWLDocumentFormat format;
        try {
            format = parser.parse(source, ontology, manager.getOntologyLoaderConfiguration());
        } catch (RuntimeException e) {
            // OWL API can trip over a file, or over two files together, instead of naming the mistake in it.
            throw new OWLParserException(e);
        }
        manager.setOntologyFormat(ontology, format);
        return new Parsed(ontology, report(ontology, format, file));
    }

    private final List<FileInfo> files = new ArrayList<>();
    private final List<Map<String,Object>> documents = new ArrayList<>();
    private boolean rootAlone;
    private boolean withImports;
    private Integer closureAxioms;
    private Integer xmlStopIndex;
    private boolean cycle;

    private void order(int i, Map<String,Integer> positions, Set<Integer> seen, List<Integer> result) {
        if (!seen.add(i)) {
            if (!result.contains(i)) cycle = true;
            return;
        }
        for (Object edge : (Collection<?>) documents.get(i).get("imports")) {
            Integer file = positions.get(request((String) edge));
            if (file != null) order(file, positions, seen, result);
        }
        result.add(i);
    }

    private String inspect() throws Exception {
        // The first pass uses one fresh manager per document.
        boolean failed = false;
        for (int i = 0; i < files.size(); ++i) {
            try {
                OWLOntologyManager isolated = manager();
                Parsed result = read(i, isolated);
                if (isolated.getOntologies().size() != 1) return "axiom-reader";
                documents.set(i, result.doc);
                if (i == 0) rootAlone = true;
            } catch (ExternalXml | XmlLimit e) {
                throw e;
            } catch (OWLParserException | SAXException e) {
                failed = true;
            }
        }
        if (failed) return "axiom-parse";
        // Two files can resolve their relative names to the same identity.
        // Keep both isolated observations even when one manager cannot hold both.
        Set<List<Object>> identities = new HashSet<>();
        for (var doc : documents) {
            Object name = doc.get("ontology_iri");
            if (name != null && !identities.add(Arrays.asList(name, doc.get("version_iri"))))
                return "axiom-scope";
        }

        // Load the supplied dependencies before the main document. Every declared
        // edge must reach its own supplied ontology in the shared manager.
        SuppliedManager shared = new SuppliedManager();
        Map<String,OWLOntology> supplied = new HashMap<>();
        List<Map<String,Object>> combined = new ArrayList<>(documents);
        Map<String,Integer> positions = new HashMap<>();
        for (int i = 0; i < files.size(); ++i) positions.put(files.get(i).asked, i);
        List<Integer> sequence = new ArrayList<>();
        order(0, positions, new HashSet<>(), sequence);
        if (sequence.size() != files.size()) return "axiom-scope";
        if (cycle) return "axiom-cycle";
        for (int i : sequence) {
            FileInfo file = files.get(i);
            Parsed result = read(i, shared);
            shared.addCopy(file.asked, result.ontology);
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
                if (actual == null || !actual.equals(supplied.get(request(d.getIRI().toString())))) return "axiom-scope";
            }
        }
        for (int i = 0; i < files.size(); ++i) {
            OWLOntology ontology = supplied.get(files.get(i).asked);
            checkAnnotations(ontology, shared.getOntologyFormat(ontology), combined.get(i));
        }
        documents.clear();
        documents.addAll(combined);
        closureAxioms = root.getAxiomCount(Imports.INCLUDED);
        withImports = true;
        for (Map<String,Object> doc : documents) {
            if (doc.get("unparsed") instanceof Integer count && count > 0) return "axiom-unparsed";
        }
        for (Map<String,Object> doc : documents) {
            if (doc.get("guessed_annotations") instanceof Integer count && count > 0) return "axiom-guessed";
            if (doc.get("unparsed") != null && doc.get("undeclared_annotations") instanceof Integer count
                    && count > 0) return "axiom-guessed";
        }
        return null;
    }

    private void run(PrintStream output) throws IOException {
        String code = "axiom-input";
        try (BufferedReader lines = new BufferedReader(new InputStreamReader(System.in, UTF_8))) {
            for (String line; (line = lines.readLine()) != null;) {
                if (files.size() == 100) throw new IllegalArgumentException();
                files.add(FileInfo.from(line));
                documents.add(report(null, null, null));
            }
            if (!files.isEmpty()) {
                code = "axiom-reader";
                code = inspect();
            }
        } catch (OWLOntologyAlreadyExistsException | OWLOntologyDocumentAlreadyExistsException e) {
            code = "axiom-scope";
        } catch (ExternalXml e) {
            code = "axiom-external-xml";
        } catch (XmlLimit e) {
            code = "axiom-xml-limit";
        } catch (OWLParserException | SAXException e) {
            code = "axiom-parse";
        } catch (StackOverflowError e) {
            code = "axiom-depth";
        } catch (Exception e) {
            // The caller treats input and reader failures as faults of the service.
        }
        Map<String,Object> answer = new LinkedHashMap<>();
        answer.put("code", code);
        if (xmlStopIndex != null) answer.put("xml_stop_index", xmlStopIndex);
        answer.put("owlapi_version", VersionInfo.getVersionInfo().getVersion());
        answer.put("documents", documents);
        answer.put("root_alone", rootAlone);
        answer.put("with_imports", withImports);
        answer.put("closure_axioms", closureAxioms);
        output.write(new ObjectMapper().writeValueAsBytes(answer));
        output.flush();
    }

    public static void main(String[] args) throws IOException {
        PrintStream output = System.out;
        System.setOut(new PrintStream(OutputStream.nullOutputStream()));
        System.setErr(new PrintStream(OutputStream.nullOutputStream()));
        System.setProperty("jdk.xml.entityExpansionLimit", "64000");
        System.setProperty("jdk.xml.totalEntitySizeLimit", "5000000");
        System.setProperty("javax.xml.accessExternalDTD", "");
        System.setProperty("javax.xml.accessExternalSchema", "");
        System.setProperty("javax.xml.accessExternalStylesheet", "");
        new ReadAxioms().run(output);
    }
}
