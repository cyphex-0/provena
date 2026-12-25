import { Suspense } from "react";

import { DocumentsLibrary } from "@/components/documents/documents-library";
import { Skeleton } from "@/components/ui/skeleton";

function DocumentsLibraryFallback() {
  return (
    <div className="mx-auto flex w-full max-w-6xl flex-col gap-5 px-4 py-6 sm:px-6 lg:py-8">
      <div className="space-y-2">
        <Skeleton className="h-7 w-48" />
        <Skeleton className="h-4 w-72" />
      </div>
      <Skeleton className="h-28 w-full rounded-xl" />
      <Skeleton className="h-64 w-full rounded-xl" />
    </div>
  );
}

export default function DocumentsPage() {
  return (
    <Suspense fallback={<DocumentsLibraryFallback />}>
      <DocumentsLibrary />
    </Suspense>
  );
}
