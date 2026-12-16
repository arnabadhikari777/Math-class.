package hqm.questionexport;

import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStreamReader;
import java.io.PrintStream;
import java.nio.charset.StandardCharsets;

/** Entry point: reads one request line at a time from stdin, writes one response line to stdout. Silent until instructed. */
public final class Main {
    private Main() {}

    public static void main(String[] args) throws IOException {
        BufferedReader in = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8));
        PrintStream out = new PrintStream(System.out, false, StandardCharsets.UTF_8);
        String line;
        while ((line = in.readLine()) != null) {
            line = line.strip();
            if (line.isEmpty()) continue;
            Protocol.Reply r = Protocol.handleLine(line);
            out.print(r.line());
            out.print('\n');
            out.flush();
            if (!r.keepRunning()) break;
        }
    }
}
