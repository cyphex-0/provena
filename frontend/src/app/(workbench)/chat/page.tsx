import { Suspense } from "react";

import { ChatInspectorSlot } from "@/components/inspector/chat-inspector-slot";
import { Skeleton } from "@/components/ui/skeleton";

function ChatWorkbenchFallback() {
  return (
    <div className="mx-auto flex h-full w-full max-w-4xl flex-col gap-4 px-6 py-8">
      <Skeleton className="h-8 w-56" />
      <Skeleton className="h-24 w-full rounded-xl" />
      <Skeleton className="h-24 w-4/5 rounded-xl" />
    </div>
  );
}

export default function ChatWorkbenchPage() {
  return (
    <Suspense fallback={<ChatWorkbenchFallback />}>
      <ChatInspectorSlot />
    </Suspense>
  );
}
