import { Suspense } from "react";

import { DocumentInspectorClient } from "@/components/inspector/document-inspector-client";
import { Skeleton } from "@/components/ui/skeleton";

export interface DocumentInspectorRouteProps {
  params: Promise<{ documentId: string }>;
}

function DocumentInspectorSkeleton() {
  return (
    <div aria-busy="true" className="flex h-full flex-col gap-3 p-4">
      <Skeleton className="h-10 w-full rounded-lg" />
      <Skeleton className="h-9 w-full rounded-lg" />
      <div className="grid flex-1 grid-cols-1 gap-4 md:grid-cols-2">
        <Skeleton className="min-h-[420px] w-full rounded-xl" />
        <Skeleton className="min-h-[420px] w-full rounded-xl" />
      </div>
    </div>
  );
}

export default async function DocumentInspectorPage({ params }: DocumentInspectorRouteProps) {
  const { documentId } = await params;

  return (
    <Suspense fallback={<DocumentInspectorSkeleton />}>
      <DocumentInspectorClient documentId={documentId} />
    </Suspense>
  );
}
