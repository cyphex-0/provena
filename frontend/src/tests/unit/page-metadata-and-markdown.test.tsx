import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  describeExtractionMode,
  describeTriageReason,
  INSPECTOR_SANITIZE_SCHEMA,
  inspectorUrlTransform,
} from "@/components/inspector/document-inspector-utils";
import { PageMetadataBar } from "@/components/inspector/page-metadata-bar";
import { SyncedMarkdownPanel } from "@/components/inspector/synced-markdown-panel";
import { TooltipProvider } from "@/components/ui/tooltip";
import type { PageDetailResponse } from "@/lib/api/endpoints/inspector";

const ASSET_KNOWN_ID = "55555555-5555-4555-8555-555555555551";
const ASSET_EXTRA_ID = "55555555-5555-4555-8555-555555555552";

function makeAssets(): PageDetailResponse["assets"] {
  return [
    {
      id: ASSET_KNOWN_ID,
      asset_type: "chart_crop",
      caption: "Q3 SME Rate Trend Chart",
      url: "https://storage.test/chart-q3.webp",
      expires_in: 600,
      content_type: "image/webp",
    },
  ];
}

function assertNoBorderLeftClasses(container: HTMLElement) {
  const allElements = [container, ...Array.from(container.querySelectorAll("*"))];
  for (const el of allElements) {
    const cls = el.getAttribute("class") ?? "";
    expect(cls).not.toMatch(/(?:^|\s)border-l(?:-\S+)?(?:\s|$)/);
  }
}

describe("document-inspector-utils security schema & metadata helpers", () => {
  it("configures INSPECTOR_SANITIZE_SCHEMA with provena-asset src only and safe href protocols", () => {
    expect(INSPECTOR_SANITIZE_SCHEMA.protocols?.src).toEqual(["provena-asset"]);
    expect(INSPECTOR_SANITIZE_SCHEMA.protocols?.href).toEqual(["http", "https", "mailto"]);
    expect(INSPECTOR_SANITIZE_SCHEMA.tagNames ?? []).not.toContain("script");
    expect(INSPECTOR_SANITIZE_SCHEMA.attributes?.img).toEqual(["src", "alt", "title"]);
  });

  it("allows provena-asset only on img src and blocks external/data/javascript URLs", () => {
    expect(inspectorUrlTransform(`provena-asset:${ASSET_KNOWN_ID}`, "src")).toBe(
      `provena-asset:${ASSET_KNOWN_ID}`,
    );
    expect(inspectorUrlTransform("https://evil.test/x.png", "src")).toBe("");
    expect(inspectorUrlTransform("http://evil.test/x.png", "src")).toBe("");
    expect(inspectorUrlTransform("data:image/png;base64,abc", "src")).toBe("");
    expect(inspectorUrlTransform("javascript:alert(1)", "src")).toBe("");
    expect(inspectorUrlTransform("provena-asset:bad/path", "src")).toBe("");

    expect(inspectorUrlTransform("https://example.com/doc", "href")).toBe(
      "https://example.com/doc",
    );
    expect(inspectorUrlTransform("mailto:info@example.com", "href")).toBe(
      "mailto:info@example.com",
    );
    expect(inspectorUrlTransform("javascript:alert(1)", "href")).toBe("");
    expect(inspectorUrlTransform(`provena-asset:${ASSET_KNOWN_ID}`, "href")).toBe("");
  });

  it("maps extraction modes and triage reasons accurately", () => {
    expect(describeExtractionMode("digital").label).toBe("Fast Digital Extraction");
    expect(describeExtractionMode("vision").label).toBe("Vision Parsing");
    expect(describeExtractionMode("skipped_blank").label).toBe("Skipped (Blank)");
    expect(describeExtractionMode("text_direct").label).toBe("Direct Text Extraction");
    expect(describeTriageReason("bijoy_broken_cmap")).toMatch(/Legacy Bengali font detected/i);
    expect(describeTriageReason("blank")).toMatch(/blank/i);
  });
});

describe("PageMetadataBar", () => {
  afterEach(() => {
    cleanup();
  });

  it("renders Fast Digital Extraction, Vision Parsing, and Skipped (Blank) badges cleanly", () => {
    const { rerender, container } = render(
      <TooltipProvider>
        <PageMetadataBar
          pageNumber={1}
          extractionMode="digital"
          triageReason="clean_digital"
          status="ready"
          lowOcrConfidence={false}
          ocrConfidence={null}
          hasTables={false}
          hasCharts={false}
        />
      </TooltipProvider>,
    );
    expect(screen.getByText("Fast Digital Extraction")).toBeInTheDocument();
    expect(screen.queryByText(/Low OCR Confidence/i)).not.toBeInTheDocument();
    assertNoBorderLeftClasses(container);

    rerender(
      <TooltipProvider>
        <PageMetadataBar
          pageNumber={4}
          extractionMode="vision"
          triageReason="bijoy_broken_cmap"
          status="ready"
          lowOcrConfidence
          ocrConfidence={0.62}
          hasTables
          hasCharts
        />
      </TooltipProvider>,
    );
    expect(screen.getByText("Vision Parsing")).toBeInTheDocument();
    expect(screen.getByText("Low OCR Confidence on p.4")).toBeInTheDocument();
    expect(screen.getByText("Tables")).toBeInTheDocument();
    expect(screen.getByText("Charts")).toBeInTheDocument();
    expect(screen.getByText("OCR 62%")).toBeInTheDocument();
    assertNoBorderLeftClasses(container);

    rerender(
      <TooltipProvider>
        <PageMetadataBar
          pageNumber={7}
          extractionMode="skipped_blank"
          triageReason="blank"
          status="skipped"
          lowOcrConfidence={false}
          ocrConfidence={null}
          hasTables={false}
          hasCharts={false}
        />
      </TooltipProvider>,
    );
    expect(screen.getByText("Skipped (Blank)")).toBeInTheDocument();
    assertNoBorderLeftClasses(container);
  });

  it("exposes triage reason tooltip text for bijoy_broken_cmap on focus/hover", async () => {
    render(
      <TooltipProvider delayDuration={0}>
        <PageMetadataBar
          pageNumber={3}
          extractionMode="vision"
          triageReason="bijoy_broken_cmap"
          status="ready"
          lowOcrConfidence={false}
          ocrConfidence={null}
          hasTables={false}
          hasCharts={false}
        />
      </TooltipProvider>,
    );

    const trigger = screen.getByRole("button", { name: /Triage reason/i });
    fireEvent.focus(trigger);

    await waitFor(() => {
      const tooltips = screen.getAllByText(/Legacy Bengali font detected — parsed via Vision/i);
      expect(tooltips.length).toBeGreaterThanOrEqual(1);
    });
  });

  it("renders loading skeleton without border-l stripes", () => {
    const { container } = render(
      <TooltipProvider>
        <PageMetadataBar
          pageNumber={1}
          extractionMode={null}
          triageReason={null}
          status={null}
          lowOcrConfidence={false}
          ocrConfidence={null}
          hasTables={false}
          hasCharts={false}
          isLoading
        />
      </TooltipProvider>,
    );
    expect(container.querySelector('[aria-busy="true"]')).toBeInTheDocument();
    assertNoBorderLeftClasses(container);
  });
});

describe("SyncedMarkdownPanel", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(() => {
    cleanup();
  });

  it("resolves known provena-asset:<id> to inlined assets[].url and strips external/data/javascript images", () => {
    const markdown = [
      "Annual SME report chart:",
      "",
      `![Q3 Rate Chart](provena-asset:${ASSET_KNOWN_ID})`,
      "![Missing Chart](provena-asset:missing-id)",
      "![External Evil](https://evil.test/x.png)",
      "![Data Evil](data:image/png;base64,iVBORw0KGgo=)",
      "![Js Evil](javascript:alert(1))",
      '<img src="https://evil.test/raw.png" alt="raw" />',
    ].join("\n");

    const { container } = render(
      <SyncedMarkdownPanel
        pageNumber={2}
        markdownContent={markdown}
        assets={makeAssets()}
        extractionMode="vision"
      />,
    );

    const imgs = container.querySelectorAll("img");
    expect(imgs).toHaveLength(1);
    expect(imgs[0]).toHaveAttribute("src", "https://storage.test/chart-q3.webp");
    expect(imgs[0]).toHaveAttribute("referrerpolicy", "no-referrer");

    // Unknown provena-asset shows placeholder without emitting an img tag.
    expect(screen.getByText(/Visual crop unavailable/i)).toBeInTheDocument();

    // Ensure no external/data/javascript URLs remain in any src attribute.
    const allSrc = Array.from(container.querySelectorAll("[src]")).map((el) =>
      el.getAttribute("src"),
    );
    expect(allSrc).toEqual(["https://storage.test/chart-q3.webp"]);
    assertNoBorderLeftClasses(container);
  });

  it("triggers one-shot page refresh on asset image error and never loops", async () => {
    const onRefreshPage = vi.fn().mockResolvedValue(undefined);
    const markdown = `![Q3 Rate Chart](provena-asset:${ASSET_KNOWN_ID})`;

    render(
      <SyncedMarkdownPanel
        pageNumber={2}
        markdownContent={markdown}
        assets={makeAssets()}
        extractionMode="vision"
        onRefreshPage={onRefreshPage}
      />,
    );

    const img = screen.getByRole("img", { name: "Q3 Rate Chart" });
    fireEvent.error(img);

    await waitFor(() => {
      expect(onRefreshPage).toHaveBeenCalledTimes(1);
    });

    // Second error on the same asset ID must not trigger another automatic refresh.
    fireEvent.error(img);
    await waitFor(() => {
      expect(screen.getByText(/Preview expired or unavailable/i)).toBeInTheDocument();
    });
    expect(onRefreshPage).toHaveBeenCalledTimes(1);

    // Manual Reload preview clears the failed guard and retries once.
    fireEvent.click(screen.getByRole("button", { name: /Reload preview/i }));
    await waitFor(() => {
      expect(onRefreshPage).toHaveBeenCalledTimes(2);
    });
  });

  it("renders GFM tables and unreferenced page crops cleanly", () => {
    const markdown = [
      "| Sector | Rate |",
      "| --- | --- |",
      "| Manufacturing | 10.5% |",
      "| নারী উদ্যোক্তা | ৯.৫% |",
    ].join("\n");

    const assets: PageDetailResponse["assets"] = [
      ...makeAssets(),
      {
        id: ASSET_EXTRA_ID,
        asset_type: "diagram_crop",
        caption: "Approval Workflow Diagram",
        url: "https://storage.test/diagram.webp",
        expires_in: 600,
        content_type: "image/webp",
      },
    ];

    render(
      <SyncedMarkdownPanel
        pageNumber={4}
        markdownContent={markdown}
        assets={assets}
        extractionMode="digital"
      />,
    );

    expect(screen.getByRole("table")).toBeInTheDocument();
    expect(screen.getByText("Manufacturing")).toBeInTheDocument();
    expect(screen.getByText("নারী উদ্যোক্তা")).toBeInTheDocument();
    expect(screen.getByRole("img", { name: "Q3 SME Rate Trend Chart" })).toBeInTheDocument();
    expect(screen.getByRole("img", { name: "Approval Workflow Diagram" })).toBeInTheDocument();
  });

  it("highlights matching excerpt safely, calls scrollIntoView when available, and clears highlight", () => {
    const onClearHighlight = vi.fn();
    const scrollIntoViewMock = vi.fn();
    HTMLElement.prototype.scrollIntoView = scrollIntoViewMock;

    render(
      <SyncedMarkdownPanel
        pageNumber={4}
        markdownContent="Collateral threshold is (40 lakh BDT) per BRPD-14."
        assets={[]}
        extractionMode="digital"
        highlight="(40 lakh BDT)"
        onClearHighlight={onClearHighlight}
      />,
    );

    const mark = screen.getByText("(40 lakh BDT)", { selector: "mark" });
    expect(mark).toBeInTheDocument();
    expect(scrollIntoViewMock).toHaveBeenCalledTimes(1);
    expect(screen.getByText(/Matched on p\.4/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Clear highlight/i }));
    expect(onClearHighlight).toHaveBeenCalledTimes(1);
  });

  it("reports unmatched highlight excerpts and handles skipped blank pages", () => {
    const { rerender } = render(
      <SyncedMarkdownPanel
        pageNumber={4}
        markdownContent="Unrelated clause text."
        assets={[]}
        extractionMode="digital"
        highlight="nonexistent snippet"
      />,
    );
    expect(screen.getByText(/not matched verbatim on this page/i)).toBeInTheDocument();

    rerender(
      <SyncedMarkdownPanel
        pageNumber={5}
        markdownContent=""
        assets={[]}
        extractionMode="skipped_blank"
      />,
    );
    expect(screen.getByText(/detected as blank during triage and skipped/i)).toBeInTheDocument();
  });
});
