"use client";

import "react-pdf/dist/Page/AnnotationLayer.css";
import "react-pdf/dist/Page/TextLayer.css";

import { useMemo } from "react";
import { Document, Page, pdfjs } from "react-pdf";

import { Skeleton } from "@/components/ui/skeleton";

import { DEFAULT_PDF_WIDTH_PX, MIN_PDF_WIDTH_PX } from "./document-inspector-utils";

if (typeof window !== "undefined") {
  pdfjs.GlobalWorkerOptions.workerSrc = "/pdf.worker.min.mjs";
}

/**
 * Hoisted constant ensuring cross-origin presigned S3 GET requests never attach cookies
 * or credentials, and preventing `react-pdf` from recreating document loaders on re-renders.
 */
const PDF_DOCUMENT_OPTIONS = {
  withCredentials: false,
} as const;

export interface PdfReactViewerProps {
  url: string;
  pageNumber: number;
  width: number;
  onLoadSuccess?: (numPages: number) => void;
  onLoadError?: (error: Error) => void;
  onSourceError?: (error: Error) => void;
}

export default function PdfReactViewer({
  url,
  pageNumber,
  width,
  onLoadSuccess,
  onLoadError,
  onSourceError,
}: PdfReactViewerProps) {
  // Strictly memoize `file` so zooming or paging never re-downloads the PDF.
  const file = useMemo(() => ({ url }), [url]);
  const safeWidth =
    Number.isFinite(width) && width > 0
      ? Math.max(MIN_PDF_WIDTH_PX, Math.floor(width))
      : DEFAULT_PDF_WIDTH_PX;

  return (
    <Document
      file={file}
      options={PDF_DOCUMENT_OPTIONS}
      loading={
        <div aria-busy="true" className="flex flex-col items-center justify-center gap-2 py-8">
          <Skeleton
            className="h-[640px] max-w-full rounded-lg"
            style={{ width: Math.min(safeWidth, 680) }}
          />
          <p className="text-muted-foreground text-xs">Loading PDF document…</p>
        </div>
      }
      error={null}
      onLoadSuccess={(pdf) => {
        onLoadSuccess?.(pdf.numPages);
      }}
      onLoadError={(err) => {
        onLoadError?.(err instanceof Error ? err : new Error(String(err)));
      }}
      onSourceError={(err) => {
        onSourceError?.(err instanceof Error ? err : new Error(String(err)));
      }}
    >
      <Page
        pageNumber={pageNumber}
        width={safeWidth}
        renderTextLayer
        renderAnnotationLayer
        className="border-border mx-auto overflow-hidden rounded border bg-white"
        loading={
          <Skeleton
            className="mx-auto h-[640px] max-w-full rounded-lg"
            style={{ width: Math.min(safeWidth, 680) }}
          />
        }
      />
    </Document>
  );
}
