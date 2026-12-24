"use client";

import { ChatWorkbench } from "@/components/chat/chat-workbench";

import { RightInspectorPane } from "./right-inspector-pane";

/**
 * Client wrapper preserving `app/(workbench)/chat/page.tsx` as a Server Component
 * while mounting `RightInspectorPane` into `ChatWorkbench`'s `renderInspector` slot.
 */
export function ChatInspectorSlot() {
  return <ChatWorkbench renderInspector={(props) => <RightInspectorPane {...props} />} />;
}
