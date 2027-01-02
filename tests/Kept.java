import java.io.*;

/** Answers one request after the other in one process, each as the axiom reader's own main method does. The tests read
 * hundreds of files, and a start of Java for each would take most of their time. */
public class Kept {
    public static void main(String[] args) throws IOException {
        var requests = new DataInputStream(System.in);
        var answers = new DataOutputStream(System.out);
        while (true) {
            byte[] request;
            try {
                request = requests.readNBytes(requests.readInt());
            } catch (EOFException e) {
                return;
            }
            var said = new ByteArrayOutputStream();
            System.setIn(new ByteArrayInputStream(request));
            System.setOut(new PrintStream(said));
            ReadAxioms.main(args);
            answers.writeInt(said.size());
            said.writeTo(answers);
            answers.flush();
        }
    }
}
