import java.io.*;
import java.nio.file.*;
import java.net.URI;
import java.nio.ByteBuffer;
import java.nio.charset.Charset;
import java.security.MessageDigest;
import java.util.*;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import javax.xml.XMLConstants;
import javax.xml.parsers.SAXParserFactory;
import org.xml.sax.Attributes;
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
import org.semanticweb.owlapi.vocab.OWL2Datatype;
import org.semanticweb.owlapi.vocab.OWLFacet;
import org.semanticweb.owlapi.vocab.OWLRDFVocabulary;
import uk.ac.manchester.cs.owl.owlapi.OWLDataFactoryImpl;
import uk.ac.manchester.cs.owl.owlapi.OWLDisjointClassesAxiomImpl;
import uk.ac.manchester.cs.owl.owlapi.OWLLiteralImplNoCompression;
import uk.ac.manchester.cs.owl.owlapi.OWLOntologyManagerImpl;
import uk.ac.manchester.cs.owl.owlapi.concurrent.NoOpReadWriteLock;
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

    /** No parser may ask for an address. If one does, that is a fault of this program. An Error ends the process
     * without a report, and the caller takes that for a fault of the service. An exception counts as a stop of the
     * file. */
    private static class Manager extends OWLOntologyManagerImpl {
        Manager() {
            super(new Factory(), new NoOpReadWriteLock());
            OWLManager.createOWLOntologyManager().getOntologyFactories().forEach(getOntologyFactories()::add);
            setOntologyLoaderConfiguration(LOCAL);
            setIRIMappers(Set.of(iri -> { throw new AssertionError(); }));
        }
    }

    /** A literal as the file writes it: a text and a datatype. By OWL 2 two of them are the same if both are
     * (Structural Specification, 5.7). OWL API changes the texts of numbers and truth values. It compares them by their
     * values, and stops at the whole file where one has none. */
    private static final class Written extends OWLLiteralImplNoCompression {
        private static final long serialVersionUID = 1L;

        Written(String text, OWLDatatype type) { super(text, "", type); }
        @Override public int hashCode() { return super.hashCode(); }
        @Override public boolean equals(Object other) {
            return this == other || other instanceof Written literal
                && getDatatype().equals(literal.getDatatype()) && getLiteral().equals(literal.getLiteral());
        }
    }

    /** Makes the parts of an ontology as OWL API does, except where it would lose or change what a file states. */
    private static final class Factory extends OWLDataFactoryImpl {
        private static final long serialVersionUID = 1L;
        /** Stands in place of a language: the file types this text as rdf:PlainLiteral, and it is none (see plain). OWL
         * API's reader of OWL/XML would not pass that on. Only the guard writes it, and it counts in no other file. */
        private static final String NONE = " ";
        private boolean guarded;

        @Override public OWLLiteral getOWLLiteral(String text, OWLDatatype type) {
            String[] parts = type.isRDFPlainLiteral() ? plain(text) : null;
            return parts == null ? new Written(text, type) : getOWLLiteral(parts[0], parts[1]);
        }

        /** A text without a language has the datatype xsd:string, whether or not the file says so. */
        @Override public OWLLiteral getOWLLiteral(String text) {
            return new Written(text, getOWLDatatype(OWL2Datatype.XSD_STRING.getIRI()));
        }

        @Override public OWLLiteral getOWLLiteral(String text, String language) {
            if (guarded && NONE.equals(language)) return new Written(text, getRDFPlainLiteral());
            return language == null || language.isBlank() ? getOWLLiteral(text) : super.getOWLLiteral(text, language);
        }

        /** OWL API makes this one itself, for a class that is deprecated. */
        @Override public OWLLiteral getOWLLiteral(boolean value) {
            return getOWLLiteral(Boolean.toString(value), getBooleanOWLDatatype());
        }

        /** From a class that is disjoint with itself, OWL API makes another axiom, with a comment of its own. At two
         * of them it stops at the whole file: owl:Thing and owl:Nothing. */
        @Override public OWLDisjointClassesAxiom getOWLDisjointClassesAxiom(Set<? extends OWLClassExpression> classes,
                                                                            Set<? extends OWLAnnotation> annotations) {
            return new OWLDisjointClassesAxiomImpl(classes, annotations);
        }
    }

    private static final Pattern LANGUAGE = Pattern.compile("[a-zA-Z]{1,8}(?:-[a-zA-Z0-9]{1,8})*+");

    /** The text and the language, or no language, that a literal of rdf:PlainLiteral says: 'tree@en' is 'tree' in
     * English (rdf:PlainLiteral, section 3). It is null for a text of another form. That is no such literal, and it
     * stays what the file states: this text with this datatype. */
    private static String[] plain(String text) {
        int at = text.lastIndexOf('@');
        String language = text.substring(at + 1);
        return at >= 0 && (language.isEmpty() || LANGUAGE.matcher(language).matches())
            ? new String[] {text.substring(0, at), language} : null;
    }

    /** Imports are resolved exclusively by their requested document addresses.
     * No loading, including a second load with syntax autodetection, is permitted. */
    private static final class SuppliedManager extends Manager {
        private final Map<String,OWLOntology> copies = new HashMap<>();

        SuppliedManager() {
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
    private static class XmlGuard extends DefaultHandler2 {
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

    private static final String OWL = "http://www.w3.org/2002/07/owl#";
    private static final String RDF = "http://www.w3.org/1999/02/22-rdf-syntax-ns#";

    /** An element of OWL/XML: a letter for its kind, and a pattern for the kinds of its children. */
    private record Form(char kind, Pattern content) {}

    private static final Map<String,Form> FORMS = new HashMap<>();
    /** The names of an element's own attributes, in the order of the alphabet. An element that is not here has none. */
    private static final Map<String,Pattern> ATTRIBUTES = new HashMap<>();

    private static void form(char kind, String content, String... names) {
        for (String name : names) FORMS.put(name, new Form(kind, Pattern.compile(content)));
    }

    private static void attributes(String pattern, String... names) {
        for (String name : names) ATTRIBUTES.put(name, Pattern.compile(pattern));
    }

    // The W3C's schema for OWL/XML, and the rules that OWL API writes besides. S is a statement, and a an annotation,
    // which may stand anywhere in one. Only in a declaration, D, OWL API drops it behind the name. Other small letters
    // are names: class, type, object, data, and annotation property, named and anonymous individual, and IRI. C, R, and
    // O are other class expressions, data ranges, and properties.
    // A single operand where the schema asks for two loses nothing, since it is kept. OWL API drops an anonymous
    // individual from an enumeration, and fails at one in most atoms of a rule. OWL 2 is narrower than the schema in
    // two places: a key has a property, and a restriction on several data properties needs a range of several places,
    // which OWL 2 lacks.
    static {
        form('c', "", "Class"); form('t', "", "Datatype"); form('o', "", "ObjectProperty");
        form('d', "", "DataProperty"); form('p', "", "AnnotationProperty"); form('n', "", "NamedIndividual");
        form('m', "", "AnonymousIndividual"); form('i', "", "IRI", "AbbreviatedIRI"); form('L', "", "Literal");
        form('a', "p[imL]", "Annotation"); form('P', "", "Prefix"); form('I', "", "Import"); form('0', "", "Ontology");
        form('O', "o", "ObjectInverseOf"); form('X', "[oO]+", "ObjectPropertyChain");
        form('R', "[tR]+", "DataIntersectionOf", "DataUnionOf"); form('R', "[tR]", "DataComplementOf");
        form('R', "L+", "DataOneOf"); form('R', "tF+", "DatatypeRestriction"); form('F', "L", "FacetRestriction");
        form('C', "[cC]+", "ObjectIntersectionOf", "ObjectUnionOf"); form('C', "[cC]", "ObjectComplementOf");
        form('C', "n+", "ObjectOneOf"); form('C', "[oO][cC]", "ObjectSomeValuesFrom", "ObjectAllValuesFrom");
        form('C', "[oO][nm]", "ObjectHasValue"); form('C', "[oO]", "ObjectHasSelf");
        form('C', "[oO][cC]?", "ObjectMinCardinality", "ObjectMaxCardinality", "ObjectExactCardinality");
        form('C', "d[tR]", "DataSomeValuesFrom", "DataAllValuesFrom"); form('C', "dL", "DataHasValue");
        form('C', "d[tR]?", "DataMinCardinality", "DataMaxCardinality", "DataExactCardinality");
        form('D', "a*[ctodpn]", "Declaration"); form('S', "[cC]{2}", "SubClassOf");
        form('S', "[cC]+", "EquivalentClasses", "DisjointClasses"); form('S', "c[cC]+", "DisjointUnion");
        form('S', "[oOX][oO]", "SubObjectPropertyOf"); form('S', "[oO]{2}", "InverseObjectProperties");
        form('S', "[oO]+", "EquivalentObjectProperties", "DisjointObjectProperties");
        form('S', "[oO][cC]", "ObjectPropertyDomain", "ObjectPropertyRange");
        form('S', "[oO]", "FunctionalObjectProperty", "InverseFunctionalObjectProperty", "ReflexiveObjectProperty",
             "IrreflexiveObjectProperty", "SymmetricObjectProperty", "AsymmetricObjectProperty",
             "TransitiveObjectProperty");
        form('S', "dd", "SubDataPropertyOf"); form('S', "d+", "EquivalentDataProperties", "DisjointDataProperties");
        form('S', "d[cC]", "DataPropertyDomain"); form('S', "d[tR]", "DataPropertyRange");
        form('S', "d", "FunctionalDataProperty"); form('S', "t[tR]", "DatatypeDefinition");
        form('S', "[cC]([oO]+d*|d+)", "HasKey"); form('S', "[nm]+", "SameIndividual", "DifferentIndividuals");
        form('S', "[cC][nm]", "ClassAssertion");
        form('S', "[oO][nm]{2}", "ObjectPropertyAssertion", "NegativeObjectPropertyAssertion");
        form('S', "d[nm]L", "DataPropertyAssertion", "NegativeDataPropertyAssertion");
        form('S', "p[im][imL]", "AnnotationAssertion"); form('S', "pp", "SubAnnotationPropertyOf");
        form('S', "pi", "AnnotationPropertyDomain", "AnnotationPropertyRange");
        form('S', "BH", "DLSafeRule"); form('B', "T*", "Body"); form('H', "T*", "Head"); form('V', "", "Variable");
        form('T', "[cC][Vn]", "ClassAtom"); form('T', "[tR][VL]", "DataRangeAtom");
        form('T', "[oO][Vn]{2}", "ObjectPropertyAtom"); form('T', "d[Vnm][VL]", "DataPropertyAtom");
        form('T', "[VL]*", "BuiltInAtom"); form('T', "[Vn]{2}", "SameIndividualAtom", "DifferentIndividualsAtom");
        attributes("IRI|abbreviatedIRI", "Class", "Datatype", "ObjectProperty", "DataProperty", "AnnotationProperty",
                   "NamedIndividual", "Variable", "BuiltInAtom");
        attributes("cardinality", "ObjectMinCardinality", "ObjectMaxCardinality", "ObjectExactCardinality",
                   "DataMinCardinality", "DataMaxCardinality", "DataExactCardinality");
        attributes("nodeID", "AnonymousIndividual"); attributes("(datatypeIRI)?", "Literal");
        attributes("facet", "FacetRestriction"); attributes("IRI name", "Prefix");
        attributes("(ontologyIRI( versionIRI)?)?", "Ontology");
    }

    /** Holds every statement of an OWL/XML file against the standard, and writes the sound ones out for OWL API, with
     * each name in full. Left to itself, OWL API drops or misreads a statement of another form without a word, and for
     * one value that it cannot read it refuses the whole file. It also joins a base and a relative name as text, where
     * the standard asks for XML Base and RFC 3986. */
    private static final class StatementGuard extends XmlGuard {
        /** One element that is open, with the base and the language that hold in it. */
        private record Element(Form form, String name, String base, String language, Map<String,String> own,
                               StringBuilder children, StringBuilder text) {}

        /** No longer name is read, and no longer base, since each name is written out in full. */
        private static final int LONGEST = 8000;
        private static final Pattern NONE = Pattern.compile("");
        private static final Set<String> ROOT = Set.of("ontologyIRI", "versionIRI");
        private static final Set<String> DOTS = Set.of(".", "..", "/.", "/..");
        /** What OWL API takes for a name: these attributes of these elements, of any namespace, wherever they stand.
         * Two come from before OWL 2, 'URI' and 'annotationURI'. */
        private static final Map<String,Set<String>> THEIRS = new HashMap<>(Map.of("Literal", Set.of("datatypeIRI"),
            "FacetRestriction", Set.of("facet"), "Annotation", Set.of("annotationURI")));
        static {
            for (String name : List.of("Class", "Datatype", "ObjectProperty", "DataProperty", "AnnotationProperty",
                                       "NamedIndividual", "Variable", "BuiltInAtom"))
                THEIRS.put(name, Set.of("IRI", "URI", "abbreviatedIRI"));
        }
        private static final String XML = XMLConstants.XML_NS_URI, XSI = XMLConstants.W3C_XML_SCHEMA_INSTANCE_NS_URI;
        /** The signs of a name by the schema for OWL/XML, which are those of XML: the first one, and the others. */
        private static final String FIRST = "A-Za-z\\u00C0-\\u00D6\\u00D8-\\u00F6\\u00F8-\\u02FF\\u0370-\\u037D"
            + "\\u037F-\\u1FFF\\u200C\\u200D\\u2070-\\u218F\\u2C00-\\u2FEF\\u3001-\\uD7FF\\uF900-\\uFDCF"
            + "\\uFDF0-\\uFFFD\\x{10000}-\\x{EFFFF}";
        private static final String OTHER = FIRST + "_0-9\\u00B7\\u0300-\\u036F\\u203F\\u2040-";
        /** OWL API itself writes '_:a' for the individual 'a', which the schema does not allow. */
        private static final Pattern NODE = Pattern.compile("(?:_:)?([_" + FIRST + "][." + OTHER + "]*)");
        private static final String REST = "(?:[." + OTHER + "]*[" + OTHER + "])?";
        private static final String PREFIX = "(?:[" + FIRST + "]" + REST + ")?";
        private static final Pattern SHORT = Pattern.compile(PREFIX + ":(?:[_0-9" + FIRST + "]" + REST + ")?");
        private static final Pattern SCHEME = Pattern.compile("[a-zA-Z][a-zA-Z0-9+.-]*:");
        /** The parts of a reference: scheme, host, path, query, and fragment (RFC 3986, appendix B). */
        private static final Pattern PARTS = Pattern.compile(
            "((?:[a-zA-Z][a-zA-Z0-9+.-]*:)?)((?://[^/?#]*)?)([^?#]*)((?:\\?[^#]*)?)((?:#.*)?)", Pattern.DOTALL);

        private final Deque<Element> open = new ArrayDeque<>();
        private final String address;
        /** What OWL API would make of the names by itself: its own stack of bases, its prefixes as they are written,
         * and each relative name that it has met, by its letters, with the base that held at the first meeting. */
        private final Deque<String> theirBases = new ArrayDeque<>();
        private final Map<String,String> theirPrefixes = new HashMap<>(), theirNames = new HashMap<>();
        /** Each prefix that the file declares, with its IRI, or with null where the file gives it two. A file in
         * OWL/XML must declare every one that it uses, also those of the standard (XML Serialization, 3.1). */
        private final Map<String,String> prefixes = new HashMap<>();
        private final Deque<byte[]> sound = new ArrayDeque<>();
        private final List<String> examples = new ArrayList<>();
        /** How many statements are left out, and how often OWL API would have read a name as another one. */
        private int unread, otherwise;
        /** Whether that count covers the whole file, and whether it includes the opening tag, which is no statement. */
        private boolean whole, opening;
        /** Of the present statement: its tag, its first mistake, its text for OWL API, and its own second count. */
        private String tag, mistake;
        private final StringBuilder written = new StringBuilder();
        private int here;

        /** The address of a file is the base of its names where it states none. */
        StatementGuard(String address) {
            this.address = address;
            theirBases.push(address);
        }

        @Override public void startElement(String uri, String name, String qName, Attributes attributes) {
            if (open.size() < 2) {
                tag = "<" + brief(qName) + ">";
                mistake = null;
                written.setLength(0);
                here = 0;
            }
            Element outer = open.peek();
            Form form = FORMS.get(name);
            if (outer != null) outer.children.append(form == null ? '?' : form.kind);
            String base = outer == null ? address : outer.base, stated = attributes.getValue(XML, "base");
            if (stated != null) {
                base = completed(stated.trim(), base);
                if (tooLong(base)) base = "";
            }
            theirBases.push(stated == null ? theirBases.peek() : stated.trim());
            // OWL API takes a prefix from every element of this name that has both of these. No sound name begins with
            // one that is too long, or with the blank in its place, which costs nothing to join.
            String prefix = attributes.getValue("name"), full = attributes.getValue("IRI");
            if (name.equals("Prefix") && prefix != null && full != null)
                theirPrefixes.put(prefix.replaceFirst(":$", ""), tooLong(full) ? " " : full);
            // By XML a language holds for all that stands in the element, until another one is stated. A literal that
            // states its datatype has only the language that it states itself.
            String language = outer == null || attributes.getValue("datatypeIRI") != null ? "" : outer.language;
            String said = attributes.getValue(XML, "lang");
            if (said != null) language = isLanguage(said) ? said.trim() : "";
            var own = new TreeMap<String,String>();
            var wrong = new TreeSet<String>();
            if (!uri.equals(OWL)) wrong.add(qName.equals(name) ? "xmlns" : "xmlns:" + qName.split(":")[0]);
            for (int i = 0; form != null && i < attributes.getLength(); ++i) {
                String space = attributes.getURI(i), local = attributes.getLocalName(i);
                if (THEIRS.getOrDefault(name, Set.of()).contains(local)) meet(local, attributes.getValue(i));
                if (space.isEmpty()) own.put(local, attributes.getValue(i));
                else if (!standsAnywhere(space, local, attributes.getValue(i), name)) wrong.add(attributes.getQName(i));
            }
            var element = new Element(form, qName, base, language, own, new StringBuilder(), new StringBuilder());
            open.push(element);
            boolean complete = form != null
                && ATTRIBUTES.getOrDefault(name, NONE).matcher(String.join(" ", own.keySet())).matches();
            // A prefix is no name yet. What it makes of one is looked at where it is used.
            if (form != null && form.kind != 'P') own.replaceAll((key, value) -> readable(key, value, element));
            own.forEach((key, value) -> { if (!complete || value == null) wrong.add(key); });
            if (!complete || !wrong.isEmpty()) mistake(qName, wrong);
            if (outer == null) {
                opening = mistake != null;
                if (opening) leaveOut();
                // Whatever else stands on the root, OWL API gets its two names.
                own.keySet().retainAll(ROOT);
                begin(name, own);
                keep();
            } else if (mistake == null && "PIiL".indexOf(form.kind) < 0) {
                begin(name, own);
            }
        }

        /** Blanks are signs of a literal, also if a document type in the file expects elements there. */
        @Override public void ignorableWhitespace(char[] signs, int start, int length) {
            characters(signs, start, length);
        }

        @Override public void characters(char[] signs, int start, int length) {
            Element element = open.peek();
            char kind = element.form == null ? '?' : element.form.kind;
            if ("iIL".indexOf(kind) >= 0) element.text.append(signs, start, length);
            // Between two statements this has no effect, since the next one begins without a mistake.
            else if (mistake == null && !new String(signs, start, length).trim().isEmpty())
                mistake = tag + " with text" + (open.size() > 2 ? " in <" + brief(element.name) + ">" : "");
        }

        @Override public void endElement(String uri, String name, String qName) {
            Element element = open.peek();
            boolean last = open.size() == 2;
            char kind = element.form == null ? '?' : element.form.kind;
            String children = element.children.toString(), text = element.text.toString();
            if (kind == 'i' || kind == 'I') {
                String like = name.equals("AbbreviatedIRI") ? "abbreviatedIRI" : "IRI";
                meet(like, text);
                text = readable(like, text, element);
            }
            if (open.size() == 1) {
                sound.add("</Ontology>".getBytes(UTF_8));
                theirNames.clear();
            } else if (mistake == null) {
                if (kind == 'S' || kind == 'a') children = children.replace("a", "");
                boolean fits = text != null && element.form.content.matcher(children).matches();
                if (!fits || last && "SDaPI".indexOf(kind) < 0) {
                    mistake(qName, Set.of());
                } else if (kind == 'L') {
                    literal(element.own.get("datatypeIRI"), text, element.language);
                } else if (kind == 'i' || kind == 'I') {
                    written.append(kind == 'I' ? "<Import>" : "<IRI>");
                    escape(text);
                    written.append(kind == 'I' ? "</Import>" : "</IRI>");
                } else if (kind != 'P') {
                    written.append("</").append(name).append('>');
                }
            }
            if (last) {
                if (uri.equals(OWL) && name.equals("Prefix")) declare(qName, element);
                if (mistake == null) keep(); else leaveOut();
            }
            // OWL API forgets to take the base of a prefix off its stack. So that base holds for all that follows.
            if (!name.equals("Prefix")) theirBases.pop();
            open.pop();
        }

        private void keep() {
            sound.add(written.toString().getBytes(UTF_8));
            otherwise += here;
        }

        private void leaveOut() {
            ++unread;
            sample(examples, mistake.toLowerCase(Locale.ROOT).contains("file:") ? "[name omitted]" : mistake);
        }

        /** Name the first mistake in a statement: an element, and its attributes that are wrong, or all of them if one
         * is missing or too many. Their values are not repeated, since nobody has checked them. */
        private void mistake(String element, Collection<String> attributes) {
            var shown = new StringBuilder("<").append(brief(element));
            attributes.forEach(name -> shown.append(' ').append(brief(name)).append("=\"…\""));
            mistake(shown.append('>').toString());
        }

        private void mistake(String shown) {
            if (mistake == null) mistake = open.size() > 2 ? tag + " with " + shown : shown;
        }

        /** A name of any length in a few signs, since an example only shows where to look. */
        private static String brief(String name) {
            return name.codePointCount(0, name.length()) <= 64 ? name
                : name.substring(0, name.offsetByCodePoints(0, 48)) + "…";
        }

        /** A prefix is known from its declaration on, if the file gives it one IRI. A name with a colon at its end is
         * the same name, as OWL API has it. */
        private void declare(String shown, Element prefix) {
            String name = prefix.own.getOrDefault("name", "").replaceFirst(":$", "");
            String iri = completed(prefix.own.getOrDefault("IRI", "").trim(), prefix.base);
            if (!name.matches(PREFIX)) mistake(shown, Set.of("name"));
            if (mistake != null || !isName(iri + "a")) {
                mistake(shown, Set.of("IRI"));
            } else if (!iri.equals(prefixes.getOrDefault(name, iri))) {
                mistake(shown, Set.of("name"));
                prefixes.put(name, null);
            } else {
                prefixes.put(name, iri);
            }
        }

        /** What XML, and XML Schema for its own use, let stand on any element. A type can only repeat its own. A wrong
         * language does not matter to the address of an import. */
        private static boolean standsAnywhere(String space, String name, String value, String element) {
            if (space.equals(XML))
                return name.matches("base|space|id") || name.equals("lang")
                    && (isLanguage(value) || element.equals("Import"));
            return space.equals(XSI) && (name.matches("(s|noNamespaceS)chemaLocation")
                || name.equals("type") && value.substring(value.lastIndexOf(':') + 1).trim().equals(element));
        }

        /** A value as OWL API can read it, and a name in full, or null. White space around an IRI or a number does not
         * count, by XML Schema. */
        private String readable(String attribute, String value, Element element) {
            return switch (attribute) {
                case "cardinality" -> isNumber(value.trim()) ? value.trim() : null;
                case "nodeID" -> {
                    Matcher is = NODE.matcher(value.trim());
                    yield is.matches() ? is.group(1) : null;
                }
                case "abbreviatedIRI" -> {
                    if (!SHORT.matcher(value).matches()) yield null;
                    int colon = value.indexOf(':');
                    String start = prefixes.get(value.substring(0, colon)), name = start + value.substring(colon + 1);
                    if (start == null || !isName(name)) yield null;
                    count(name, theirs(value));
                    yield name;
                }
                case "IRI", "datatypeIRI", "facet", "ontologyIRI", "versionIRI" -> {
                    String written = value.trim(), name = completed(written, element.base);
                    // OWL API takes the two names of the root as they stand, blanks too, and completes neither.
                    if (ROOT.contains(attribute)) {
                        if (!name.equals(value)) ++here;
                        yield name;
                    }
                    if (!isName(name) || attribute.equals("facet") && !isFacet(name)) yield null;
                    count(name, written);
                    yield name;
                }
                default -> value;
            };
        }

        /** A short name as OWL API writes it out. One without a colon has the empty prefix there. */
        private String theirs(String value) {
            int colon = value.indexOf(':');
            return theirPrefixes.getOrDefault(value.substring(0, Math.max(colon, 0)), "") + value.substring(colon + 1);
        }

        /** Put a name into OWL API's books, sound or not, and also from a statement that is left out. Wherever OWL API
         * meets the same letters again, it takes the same name, under another base too. */
        private void meet(String attribute, String value) {
            String written = attribute.equals("abbreviatedIRI") ? theirs(value) : value.trim();
            if (!SCHEME.matcher(written).lookingAt()) theirNames.putIfAbsent(written, theirBases.peek());
        }

        /** Note a name that OWL API by itself would have read as another one. It puts a relative name behind its base
         * as text, and takes one with a scheme as it is. */
        private void count(String full, String written) {
            if (full.equals(written)) return;
            String base = theirNames.getOrDefault(written, "");
            // The two are not joined, since each name would then bring a copy of the base.
            boolean same = full.length() == base.length() + written.length();
            if (!same || !full.startsWith(base) || !full.endsWith(written)) ++here;
        }

        /** In whole signs, as the header reader counts them. */
        private static boolean tooLong(String value) {
            return value.length() > LONGEST && value.codePointCount(0, value.length()) > LONGEST;
        }

        /** A value of xml:lang. An empty one takes the language around it away. */
        private static boolean isLanguage(String value) {
            return value.isEmpty() || LANGUAGE.matcher(value.trim()).matches();
        }

        private static boolean isName(String value) {
            try {
                return !tooLong(value) && URI.create(value).isAbsolute();
            } catch (IllegalArgumentException e) {
                return false;
            }
        }

        private static boolean isNumber(String value) {
            try {
                return value.matches("[+-]?[0-9]+") && Integer.parseInt(value) >= 0;
            } catch (NumberFormatException e) {
                return false;
            }
        }

        private static boolean isFacet(String value) {
            return Arrays.stream(OWLFacet.values()).anyMatch(facet -> facet.getIRI().toString().equals(value));
        }

        /** A reference in full, as RFC 3986 completes it (section 5.2). One with a scheme stays as it is written. So
         * does one that begins with a part like ':a', since it is none (section 4.2). */
        private static String completed(String reference, String base) {
            Matcher is = PARTS.matcher(reference), of = PARTS.matcher(base);
            if (!is.matches() || !is.group(1).isEmpty() || !of.matches() || of.group(1).isEmpty()) return reference;
            int colon = is.group(3).indexOf(':');
            if (colon >= 0 && is.group(3).lastIndexOf('/', colon) < 0) return reference;
            String host = of.group(2), path = of.group(3), query = is.group(4);
            if (!is.group(2).isEmpty()) {
                host = is.group(2);
                path = withoutDots(is.group(3));
            } else if (is.group(3).isEmpty()) {
                if (query.isEmpty()) query = of.group(4);
            } else {
                String folder = path.isEmpty() && !host.isEmpty() ? "/" : path.substring(0, path.lastIndexOf('/') + 1);
                path = withoutDots(is.group(3).startsWith("/") ? is.group(3) : folder + is.group(3));
            }
            return of.group(1) + host + path + query + is.group(5);
        }

        /** Take the parts '.' and '..' out of a path (RFC 3986, section 5.2.4). Each sign is looked at a few times at
         * most, however long the path is. */
        private static String withoutDots(String path) {
            int at = 0;
            while (path.startsWith("./", at) || path.startsWith("../", at)) at = path.indexOf('/', at) + 1;
            var kept = new StringBuilder();
            for (int end; at < path.length(); at = end) {
                end = path.indexOf('/', at + 1);
                if (end < 0) end = path.length();
                String part = path.substring(at, end);
                if (part.equals("/..")) kept.setLength(Math.max(0, kept.lastIndexOf("/")));
                if (!DOTS.contains(part)) kept.append(part);
                else if (part.startsWith("/") && end == path.length()) kept.append('/');
            }
            return kept.toString();
        }

        /** The tag of a sound element. */
        private void begin(String name, Map<String,String> own) {
            written.append('<').append(name);
            if (open.size() == 1) attribute("xmlns", OWL);
            own.forEach((key, value) -> attribute(key.equals("abbreviatedIRI") ? "IRI" : key, value));
            written.append('>');
        }

        /** Write a literal as what it says: a text in a language, or a text and its datatype if it states one. */
        private void literal(String type, String text, String language) {
            if (type != null && type.equals(RDF + "PlainLiteral")) {
                // A language that the literal states itself leaves its text whole, also one with the sign '@'.
                String[] parts = language.isEmpty() ? plain(text) : null;
                if (parts != null) {
                    text = parts[0];
                    language = parts[1];
                } else if (language.isEmpty()) {
                    language = Factory.NONE;
                }
                type = null;
            } else if (type != null && !type.equals(RDF + "langString")) {
                language = "";
            }
            written.append("<Literal");
            if (!language.isEmpty()) attribute("xml:lang", language);
            else if (type != null) attribute("datatypeIRI", type);
            written.append('>');
            escape(text);
            written.append("</Literal>");
        }

        private void attribute(String name, String value) {
            written.append(' ').append(name).append("=\"");
            escape(value);
            written.append('"');
        }

        private void escape(String text) {
            for (int i = 0; i < text.length(); ++i) {
                char sign = text.charAt(i);
                if (sign < ' ' || "<>&\"".indexOf(sign) >= 0) written.append("&#").append((int) sign).append(';');
                else written.append(sign);
            }
        }

        /** The sound statements. Each is let go as it is read. */
        private InputStream text() {
            return new SequenceInputStream(new Enumeration<>() {
                @Override public boolean hasMoreElements() { return !sound.isEmpty(); }
                @Override public InputStream nextElement() { return new ByteArrayInputStream(sound.poll()); }
            });
        }

        private void tell(Map<String,Object> doc, boolean read) {
            doc.put("unparsed", unread);
            doc.put("unparsed_examples", examples);
            doc.put("unparsed_covers_file", whole);
            doc.put("unparsed_includes_opening_tag", opening);
            if (read && otherwise > 0) doc.put("name_uses_resolved_otherwise", otherwise);
        }
    }

    private static void checkXml(byte[] bytes, XmlGuard guard) throws Exception {
        SAXParserFactory factory = SAXParserFactory.newDefaultInstance();
        factory.setNamespaceAware(true);
        factory.setXIncludeAware(false);
        factory.setFeature(XMLConstants.FEATURE_SECURE_PROCESSING, true);
        factory.setFeature("http://xml.org/sax/features/external-general-entities", false);
        factory.setFeature("http://xml.org/sax/features/external-parameter-entities", false);
        factory.setFeature("http://apache.org/xml/features/nonvalidating/load-external-dtd", false);
        var parser = factory.newSAXParser();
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
        if (at < 0) lines.add(-1 - at, line);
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

    /** A file as OWL API gets it. OWL API keeps a compressed copy, and no other stays in memory while it parses. */
    private StreamDocumentSource source(int index, StatementGuard statements) throws Exception {
        FileInfo file = files.get(index);
        byte[] bytes = file.verifiedBytes();
        if (!file.syntax.equals("Turtle")) {
            try {
                checkXml(bytes, statements == null ? new XmlGuard() : statements);
                if (statements != null) statements.whole = true;
            } catch (ExternalXml | XmlLimit e) {
                xmlStopIndex = index;
                throw e;
            } finally {
                // What was left out stays told if a reader then stops at the file. A count of 0 would say that the rest
                // was read.
                if (statements != null && statements.unread > 0) statements.tell(documents.get(index), false);
            }
        }
        return new StreamDocumentSource(statements == null ? new ByteArrayInputStream(bytes) : statements.text(),
                                        IRI.create(file.answered));
    }

    private Parsed read(int index, OWLOntologyManager manager) throws Exception {
        FileInfo file = files.get(index);
        OWLParser parser = switch (file.syntax) {
            case "Turtle" -> new Turtle();
            case "RDF/XML" -> new RDFXMLParser();
            case "OWL/XML" -> new OWLXMLParser();
            default -> throw new IllegalArgumentException();
        };
        StatementGuard statements = file.syntax.equals("OWL/XML") ? new StatementGuard(file.answered) : null;
        StreamDocumentSource source = source(index, statements);
        ((Factory) manager.getOWLDataFactory()).guarded = statements != null;
        OWLOntology ontology = manager.createOntology();
        manager.setOntologyDocumentIRI(ontology, source.getDocumentIRI());
        try {
            OWLDocumentFormat format = parser.parse(source, ontology, manager.getOntologyLoaderConfiguration());
            manager.setOntologyFormat(ontology, format);
            Map<String,Object> doc = report(ontology, format, file);
            if (statements != null) statements.tell(doc, true);
            return new Parsed(ontology, doc);
        } catch (RuntimeException e) {
            // OWL API can trip over a file, or over two files together, instead of naming the mistake in it. That can
            // also come later, when it is asked for what it has read.
            throw new OWLParserException(e);
        }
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
                OWLOntologyManager isolated = new Manager();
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
        int axioms;
        try {
            OWLOntology root = supplied.get(files.get(0).asked);
            Set<OWLOntology> all = shared.getOntologies();
            if (all.size() != files.size() || !all.equals(root.getImportsClosure())) return "axiom-scope";
            for (OWLOntology ontology : all) {
                for (OWLImportsDeclaration d : ontology.getImportsDeclarations()) {
                    OWLOntology actual = shared.getImportedOntology(d);
                    if (actual == null || !actual.equals(supplied.get(request(d.getIRI().toString()))))
                        return "axiom-scope";
                }
            }
            for (int i = 0; i < files.size(); ++i) {
                OWLOntology ontology = supplied.get(files.get(i).asked);
                checkAnnotations(ontology, shared.getOntologyFormat(ontology), combined.get(i));
            }
            axioms = root.getAxiomCount(Imports.INCLUDED);
        } catch (RuntimeException e) {
            // As in read(): what OWL API cannot say of its own files is no fault of this program.
            throw new OWLParserException(e);
        }
        documents.clear();
        documents.addAll(combined);
        closureAxioms = axioms;
        withImports = true;
        for (Map<String,Object> doc : documents) {
            if (doc.get("unparsed") instanceof Integer count && count > 0) return "axiom-unparsed";
        }
        for (Map<String,Object> doc : documents) {
            if (doc.get("guessed_annotations") instanceof Integer count && count > 0) return "axiom-guessed";
            if (doc.get("guessed") != null && doc.get("undeclared_annotations") instanceof Integer count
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
        // An element with a long name is no reason to stop at the file.
        System.setProperty("jdk.xml.maxXMLNameLimit", "0");
        System.setProperty("javax.xml.accessExternalDTD", "");
        System.setProperty("javax.xml.accessExternalSchema", "");
        System.setProperty("javax.xml.accessExternalStylesheet", "");
        new ReadAxioms().run(output);
    }
}
