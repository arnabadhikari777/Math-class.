// @vitest-environment jsdom
import { describe, expect, it } from "vitest";
import { renderOcrText, reasonText } from "../src/ui/preview";
import { badge, h, progressBar } from "../src/ui/dom";

describe("OCR preview rendering", () => {
  it("highlights uncertain words and keeps confident ones plain", () => {
    const el = renderOcrText([{ id: "l1", text: "a b", confidence: 60, uncertain: true, bbox: [0, 0, 1, 1], words: [{ text: "গণিত", confidence: 95, uncertain: false }, { text: "ক্লাস", confidence: 40, uncertain: true }] }], "");
    expect(el.querySelectorAll("mark")).toHaveLength(1);
    expect(el.querySelector("mark")?.textContent).toBe("ক্লাস");
    expect(el.textContent).toContain("গণিত");
    expect(el.querySelector(".uncertain-line")).not.toBeNull();
  });
  it("falls back to the plain text when there are no lines", () => expect(renderOcrText(undefined, "hello").textContent).toBe("hello"));
  it("never turns server text into HTML (XSS)", () => {
    const evil = `<img src=x onerror="window.pwned=1"><script>window.pwned=1</script>`;
    for (const el of [renderOcrText(undefined, evil), renderOcrText([{ id: "l", text: evil, confidence: 90, uncertain: false, bbox: [0, 0, 1, 1] }], ""), badge(evil, "x"), h("p", {}, evil)]) {
      expect(el.querySelector("img,script")).toBeNull();
      expect(el.textContent).toContain("<img");
    }
    expect((window as unknown as { pwned?: number }).pwned).toBeUndefined();
  });
  it("explains review reasons in plain language", () => {
    expect(reasonText("math_unverified")).toMatch(/not verified/);
    expect(reasonText("something_new")).toBe("something_new");
  });
});

describe("progress bar", () => {
  it("clamps to 0..100 and is accessible", () => {
    expect(progressBar(150).querySelector("[role=progressbar]")?.getAttribute("aria-valuenow")).toBe("100");
    expect(progressBar(-5).querySelector(".bar-text")?.textContent).toBe("0%");
  });
});
