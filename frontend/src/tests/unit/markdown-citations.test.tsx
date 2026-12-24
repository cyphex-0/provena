import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import {
  extractCitationKeyFromHref,
  formatCitationPillLabel,
  prepareMarkdownWithCitations,
} from "@/components/chat/citation-utils";
import {
  CHAT_SANITIZE_SCHEMA,
  MarkdownWithCitations,
} from "@/components/chat/markdown-with-citations";
import type { CitationItem } from "@/components/chat/types";
import { useUiStore } from "@/lib/state/ui-store";

const DOC_1_ID = "11111111-1111-4111-8111-111111111111";
const DOC_2_ID = "22222222-2222-4222-8222-222222222222";

const SAMPLE_CITATIONS: CitationItem[] = [
  {
    citation_key: "c1",
    document_id: DOC_1_ID,
    document_filename: "SME_Loan_Policy_2023.pdf",
    primary_page: 4,
    page_numbers: [4],
    section_heading: "Section 3.2 Collateral",
    excerpt: "Maximum interest rate was 9% prior to amendment.",
    low_ocr_confidence: false,
  },
  {
    citation_key: "c2",
    document_id: DOC_2_ID,
    document_filename: "Annexure_B_Rates.pdf",
    primary_page: 2,
    page_numbers: [2, 3, 4],
    section_heading: "Table B-1",
    excerpt: "Updated cap applies to manufacturing loans.",
    low_ocr_confidence: true,
  },
  {
    citation_key: "c3",
    document_id: DOC_2_ID,
    document_filename: "BRPD_14_2025.pdf",
    primary_page: 2,
    page_numbers: [2, 5],
    section_heading: null,
    excerpt: "Effective immediately from circular date.",
    low_ocr_confidence: false,
  },
];

describe("citation-utils", () => {
  it("formats single, contiguous range, and non-contiguous multi-page pill labels", () => {
    expect(formatCitationPillLabel(SAMPLE_CITATIONS[0]!)).toBe("[SME_Loan_Policy_2023.pdf, p.4]");
    expect(formatCitationPillLabel(SAMPLE_CITATIONS[1]!)).toBe("[Annexure_B_Rates.pdf, p.2–4]");
    expect(formatCitationPillLabel(SAMPLE_CITATIONS[2]!)).toBe("[BRPD_14_2025.pdf, p.2, 5]");
  });

  it("extracts citation keys strictly from #provena-cite-* fragments", () => {
    expect(extractCitationKeyFromHref("#provena-cite-c1")).toBe("c1");
    expect(extractCitationKeyFromHref("#provena-cite-does-not-exist")).toBe("does-not-exist");
    expect(extractCitationKeyFromHref("https://example.com/#provena-cite-c1")).toBeNull();
    expect(extractCitationKeyFromHref("javascript:alert(1)")).toBeNull();
    expect(extractCitationKeyFromHref(undefined)).toBeNull();
  });

  it("keeps [[cN]] literal inside inline code and fenced code blocks", () => {
    const md = [
      "Fact [[c1]] in prose.",
      "Inline example `[[c1]]` stays literal.",
      "```md",
      "Code fence [[c1]] and [[c99]] stay literal.",
      "```",
    ].join("\n");

    const transformed = prepareMarkdownWithCitations(md, SAMPLE_CITATIONS, {
      isStreaming: false,
    });
    expect(transformed).toContain("Fact [c1](#provena-cite-c1) in prose.");
    expect(transformed).toContain("`[[c1]]`");
    expect(transformed).toContain("Code fence [[c1]] and [[c99]] stay literal.");
  });

  it("hides unmatched [[cN]] and incomplete trailing [[c... during streaming and strips on done", () => {
    const streaming = prepareMarkdownWithCitations(
      "Verified [[c1]] pending [[c99]] partial [[c1",
      SAMPLE_CITATIONS,
      { isStreaming: true },
    );
    expect(streaming).toContain("[c1](#provena-cite-c1)");
    expect(streaming).not.toContain("[[c99]]");
    expect(streaming).not.toContain("[[c1");

    const finalized = prepareMarkdownWithCitations(
      "Rate is 10% [[c1]] with note [[c99]] .",
      SAMPLE_CITATIONS,
      { isStreaming: false },
    );
    expect(finalized).toContain("[c1](#provena-cite-c1)");
    expect(finalized).not.toContain("[[c99]]");
    expect(finalized).not.toMatch(/\s+\./);
  });
});

describe("MarkdownWithCitations", () => {
  beforeEach(() => {
    useUiStore.getState().resetUi();
  });

  afterEach(() => {
    cleanup();
  });

  it("omits img from CHAT_SANITIZE_SCHEMA and clears protocols.src", () => {
    expect(CHAT_SANITIZE_SCHEMA.tagNames ?? []).not.toContain("img");
    expect(CHAT_SANITIZE_SCHEMA.protocols?.src).toEqual([]);
  });

  it("strips script, javascript/data/vbscript links, external img, data img, and provena-asset img", () => {
    const malicious = [
      "<script>window.__xss = 1; alert(1)</script>",
      '<img src="https://evil.test/x.png" onerror="alert(1)" />',
      "![tracker](https://evil.test/x.png)",
      "![svg](data:image/svg+xml;base64,PHN2Zz4=)",
      "![crop](provena-asset:11111111-1111-4111-8111-111111111111)",
      "[bad-js](javascript:alert(1))",
      "[bad-data](data:text/html,<script>alert(1)</script>)",
      "[bad-vb](vbscript:msgbox(1))",
      "[safe](https://example.org/docs)",
    ].join("\n\n");

    const { container } = render(
      <MarkdownWithCitations
        content={malicious}
        citations={SAMPLE_CITATIONS}
        isStreaming={false}
      />,
    );

    expect(container.querySelector("script")).toBeNull();
    expect(container.querySelector("img")).toBeNull();
    expect(container.innerHTML).not.toContain("provena-asset:");
    expect(container.innerHTML).not.toContain("https://evil.test/x.png");
    expect(container.innerHTML).not.toMatch(/href\s*=\s*["']\s*(javascript|data|vbscript):/i);

    const safeLink = screen.getByRole("link", { name: "safe" });
    expect(safeLink).toHaveAttribute("href", "https://example.org/docs");
    expect(safeLink).toHaveAttribute("rel", "noopener noreferrer");
    expect(safeLink).toHaveAttribute("target", "_blank");
  });

  it("turns verified #provena-cite-* into clickable pills while suppressing spoofed unmatched fragments", () => {
    const content =
      "Verified rule [[c1]] and table [[c2]]. Spoofed [fake](#provena-cite-does-not-exist) link.";

    render(
      <MarkdownWithCitations content={content} citations={SAMPLE_CITATIONS} isStreaming={false} />,
    );

    const pill1 = screen.getByRole("button", {
      name: /SME_Loan_Policy_2023\.pdf, page 4/i,
    });
    const pill2 = screen.getByRole("button", {
      name: /Annexure_B_Rates\.pdf, pages 2–4/i,
    });
    expect(pill1).toHaveTextContent("[SME_Loan_Policy_2023.pdf, p.4]");
    expect(pill2).toHaveTextContent("[Annexure_B_Rates.pdf, p.2–4]");
    expect(pill2).toHaveAttribute("data-low-ocr", "true");

    // Spoofed fragment never renders a broken citation button or clickable #provena-cite- anchor.
    expect(screen.queryByRole("button", { name: /fake|does-not-exist/i })).toBeNull();
    expect(screen.queryByRole("link", { name: /fake/i })).toBeNull();

    // Clicking pill updates Zustand Inspector state to Source Inspector Tab 1.
    fireEvent.click(pill1);
    const ui = useUiStore.getState();
    expect(ui.inspectorOpen).toBe(true);
    expect(ui.inspectorTab).toBe("source");
    expect(ui.activeCitation).toMatchObject({
      citation_key: "c1",
      document_id: DOC_1_ID,
      document_filename: "SME_Loan_Policy_2023.pdf",
      primary_page: 4,
    });
  });

  it("renders Bengali prose and GFM tables cleanly", () => {
    const content = [
      "বাংলাদেশ ব্যাংকের BRPD-14 অনুযায়ী সংশোধিত হার নিচে দেওয়া হলো [[c1]]:",
      "",
      "| খাত | পূর্বের হার | নতুন হার |",
      "| :--- | :---: | :---: |",
      "| SME | 9% | 10.5% |",
    ].join("\n");

    render(
      <MarkdownWithCitations content={content} citations={SAMPLE_CITATIONS} isStreaming={false} />,
    );

    expect(screen.getByText(/বাংলাদেশ ব্যাংকের BRPD-14/)).toBeInTheDocument();
    expect(screen.getByRole("table")).toBeInTheDocument();
    expect(screen.getByText("10.5%")).toBeInTheDocument();
  });
});
