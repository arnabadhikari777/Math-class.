import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { detectKind, formatBytes, parsePageSpec, validateFiles } from "../src/validation";

const FIX = join(__dirname, "../../shared/fixtures");
const bytes = (n: string) => new Uint8Array(readFileSync(join(FIX, n)));
const file = (name: string, data: Uint8Array | string, lastModified = 1) => new File([typeof data === "string" ? data : new Uint8Array(data)], name, { lastModified });

describe("detectKind (real fixture bytes)", () => {
  it("recognises PDFs and images by content", () => {
    expect(detectKind(bytes("text_en.pdf"))).toBe("pdf");
    expect(detectKind(bytes("en_math.png"))).toBe("image");
    expect(detectKind(new Uint8Array([0xff, 0xd8, 0xff, 0xe0, 0, 0, 0, 0, 0, 0, 0, 0]))).toBe("image");
    expect(detectKind(new TextEncoder().encode("RIFF\0\0\0\0WEBPVP8 "))).toBe("image");
  });
  it("rejects everything else, whatever the file name says", () => {
    expect(detectKind(new TextEncoder().encode("MZ executable"))).toBeNull();
    expect(detectKind(new TextEncoder().encode("<html><script>"))).toBeNull();
  });
});

describe("validateFiles", () => {
  it("accepts PDF/PNG, rejects text/empty/duplicates/oversize/too many", async () => {
    const pdf = file("a.pdf", bytes("text_en.pdf"));
    const png = file("scan.png", bytes("bn_en_line.png"));
    const res = await validateFiles([], [pdf, png, file("notes.pdf", "plain text"), file("empty.png", ""), file("a.pdf", bytes("text_en.pdf"))]);
    expect(res.accepted.map((a) => [a.file.name, a.kind])).toEqual([["a.pdf", "pdf"], ["scan.png", "image"]]);
    const reasons = Object.fromEntries(res.rejected.map((r) => [r.name, r.reason]));
    expect(reasons["notes.pdf"]).toMatch(/not a PDF or image/);
    expect(reasons["empty.png"]).toMatch(/empty/);
    expect(reasons["a.pdf"]).toMatch(/already added/);
    const big = await validateFiles([], [pdf], { maxFileBytes: 100, maxFiles: 5 });
    expect(big.rejected[0]?.reason).toMatch(/larger than/);
    const many = await validateFiles(res.accepted, [file("c.pdf", bytes("text_en.pdf"), 9)], { maxFileBytes: 1e9, maxFiles: 2 });
    expect(many.rejected[0]?.reason).toMatch(/more than 2 files/);
  });
});

describe("parsePageSpec", () => {
  it("parses lists and ranges", () => {
    expect(parsePageSpec("")).toEqual({ pages: [] });
    expect(parsePageSpec("1, 3-5,3")).toEqual({ pages: [1, 3, 4, 5] });
    expect(parsePageSpec("10")).toEqual({ pages: [10] });
  });
  it("rejects bad input", () => {
    for (const bad of ["0", "a", "5-3", "1,,2", "1-", "-4", "1;2", "1-99999"]) expect(parsePageSpec(bad)).toHaveProperty("error");
  });
});

describe("formatBytes", () => {
  it("formats", () => expect([formatBytes(10), formatBytes(2048), formatBytes(5 * 1048576)]).toEqual(["10 B", "2.0 KB", "5.0 MB"]));
});
