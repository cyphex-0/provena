"use client";

import { Activity, FileSearch, PanelRightClose, PanelRightOpen, X } from "lucide-react";
import { useCallback, useSyncExternalStore, type KeyboardEvent } from "react";

import type { RightInspectorSlotProps } from "@/components/chat/types";
import { isEditableTarget } from "@/components/layout/nav-items";
import { Button } from "@/components/ui/button";
import { Sheet, SheetContent, SheetDescription, SheetTitle } from "@/components/ui/sheet";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { useUiStore, type InspectorTab } from "@/lib/state/ui-store";
import { cn } from "@/lib/utils";

import { DecisionTraceTab } from "./decision-trace-tab";
import { SourceInspectorTab } from "./source-inspector-tab";

const DESKTOP_INSPECTOR_QUERY = "(min-width: 1280px)";

function subscribeDesktopQuery(onStoreChange: () => void): () => void {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
    return () => {};
  }
  const mq = window.matchMedia(DESKTOP_INSPECTOR_QUERY);
  const handler = () => onStoreChange();
  if (typeof mq.addEventListener === "function") {
    mq.addEventListener("change", handler);
    return () => mq.removeEventListener("change", handler);
  }
  mq.addListener(handler);
  return () => mq.removeListener(handler);
}

function getDesktopQuerySnapshot(): boolean {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
    return true;
  }
  return window.matchMedia(DESKTOP_INSPECTOR_QUERY).matches;
}

function getDesktopQueryServerSnapshot(): boolean {
  return true;
}

export interface RightInspectorPaneProps extends RightInspectorSlotProps {
  /** Optional override for expanding a specific tab from the collapsed desktop rail. */
  onOpen?: (tab?: InspectorTab) => void;
  className?: string;
}

interface InspectorPaneBodyProps {
  open: boolean;
  tab: InspectorTab;
  activeCitation: RightInspectorSlotProps["activeCitation"];
  activeTraceMessageId: string | null;
  streamingTraceMessageId: string | null;
  streamingTraceSteps: RightInspectorSlotProps["streamingTraceSteps"];
  isTraceStreaming: boolean;
  workspaceId: string | null;
  onClose: () => void;
  onTabChange: (tab: InspectorTab) => void;
}

function InspectorPaneBody({
  open,
  tab,
  activeCitation,
  activeTraceMessageId,
  streamingTraceMessageId,
  streamingTraceSteps,
  isTraceStreaming,
  workspaceId,
  onClose,
  onTabChange,
}: InspectorPaneBodyProps) {
  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="border-border flex shrink-0 items-center justify-between gap-2 border-b px-4 py-2.5">
        <div className="flex min-w-0 items-center gap-2">
          <PanelRightClose className="text-muted-foreground size-4 shrink-0" aria-hidden="true" />
          <h2 className="text-foreground truncate text-sm font-semibold tracking-tight">
            Inspector
          </h2>
        </div>

        <Button
          type="button"
          variant="ghost"
          size="icon"
          aria-label="Close inspector"
          onClick={onClose}
          className="text-muted-foreground hover:text-foreground size-8 shrink-0"
        >
          <X className="size-4" aria-hidden="true" />
        </Button>
      </div>

      <Tabs
        value={tab}
        onValueChange={(nextValue) => onTabChange(nextValue === "trace" ? "trace" : "source")}
        className="flex min-h-0 flex-1 flex-col gap-0"
      >
        <div className="border-border shrink-0 border-b px-4 py-2.5">
          <TabsList className="grid w-full grid-cols-2">
            <TabsTrigger value="source" className="text-xs">
              <FileSearch className="size-3.5" aria-hidden="true" />
              <span>Source Inspector</span>
            </TabsTrigger>
            <TabsTrigger value="trace" className="text-xs">
              <Activity className="size-3.5" aria-hidden="true" />
              <span>Decision Trace</span>
              {isTraceStreaming ? (
                <span
                  aria-label="Live trace streaming"
                  className="bg-status-crosscheck-solid size-1.5 shrink-0 rounded-full"
                />
              ) : null}
            </TabsTrigger>
          </TabsList>
        </div>

        <TabsContent value="source" className="min-h-0 flex-1 overflow-y-auto px-4 py-4">
          <SourceInspectorTab
            citation={activeCitation}
            workspaceId={workspaceId}
            enabled={open && tab === "source"}
          />
        </TabsContent>

        <TabsContent value="trace" className="min-h-0 flex-1 overflow-y-auto px-4 py-4">
          <DecisionTraceTab
            activeTraceMessageId={activeTraceMessageId}
            streamingTraceMessageId={streamingTraceMessageId}
            streamingTraceSteps={streamingTraceSteps}
            isTraceStreaming={isTraceStreaming}
            enabled={open && tab === "trace"}
          />
        </TabsContent>
      </Tabs>
    </div>
  );
}

export function RightInspectorPane({
  open,
  tab,
  activeCitation,
  activeTraceMessageId,
  streamingTraceMessageId = null,
  streamingTraceSteps,
  isTraceStreaming,
  workspaceId,
  onClose,
  onTabChange,
  onOpen,
  className,
}: RightInspectorPaneProps) {
  const isDesktop = useSyncExternalStore(
    subscribeDesktopQuery,
    getDesktopQuerySnapshot,
    getDesktopQueryServerSnapshot,
  );

  const handleOpenTab = useCallback(
    (targetTab: InspectorTab) => {
      if (onOpen) {
        onOpen(targetTab);
        return;
      }
      useUiStore.getState().openInspector(targetTab);
    },
    [onOpen],
  );

  const handleAsideKeyDown = useCallback(
    (event: KeyboardEvent<HTMLElement>) => {
      if (event.key !== "Escape" || event.defaultPrevented) {
        return;
      }
      if (isEditableTarget(event.target)) {
        return;
      }
      event.preventDefault();
      onClose();
    },
    [onClose],
  );

  if (!isDesktop) {
    return (
      <Sheet
        open={open}
        onOpenChange={(nextOpen) => {
          if (!nextOpen) {
            onClose();
          }
        }}
      >
        <SheetContent
          side="right"
          showCloseButton={false}
          data-slot="right-inspector-pane"
          data-mode="drawer"
          className={cn(
            "border-border bg-background flex w-[min(26rem,94vw)] max-w-none flex-col gap-0 border-l p-0",
            className,
          )}
        >
          <SheetTitle className="sr-only">Evidence inspector</SheetTitle>
          <SheetDescription className="sr-only">
            Inspect cited source excerpts, linked chart crops, and the agent Decision Trace.
          </SheetDescription>

          <InspectorPaneBody
            open={open}
            tab={tab}
            activeCitation={activeCitation}
            activeTraceMessageId={activeTraceMessageId}
            streamingTraceMessageId={streamingTraceMessageId}
            streamingTraceSteps={streamingTraceSteps}
            isTraceStreaming={isTraceStreaming}
            workspaceId={workspaceId}
            onClose={onClose}
            onTabChange={onTabChange}
          />
        </SheetContent>
      </Sheet>
    );
  }

  if (!open) {
    return (
      <aside
        aria-label="Collapsed evidence inspector"
        data-slot="right-inspector-rail"
        data-open="false"
        data-mode="desktop"
        className={cn(
          "border-border bg-surface-subtle/40 hidden h-full w-10 shrink-0 flex-col items-center gap-1 border-l py-2.5 xl:flex",
          className,
        )}
      >
        <Tooltip>
          <TooltipTrigger asChild>
            <Button
              type="button"
              variant="ghost"
              size="icon"
              aria-label="Open Source Inspector"
              aria-expanded={false}
              onClick={() => handleOpenTab("source")}
              className="text-muted-foreground hover:text-foreground size-8"
            >
              <FileSearch className="size-4" aria-hidden="true" />
            </Button>
          </TooltipTrigger>
          <TooltipContent side="left">Source Inspector</TooltipContent>
        </Tooltip>

        <Tooltip>
          <TooltipTrigger asChild>
            <Button
              type="button"
              variant="ghost"
              size="icon"
              aria-label="Open Decision Trace"
              aria-expanded={false}
              onClick={() => handleOpenTab("trace")}
              className="text-muted-foreground hover:text-foreground relative size-8"
            >
              <Activity className="size-4" aria-hidden="true" />
              {isTraceStreaming ? (
                <span
                  aria-hidden="true"
                  className="bg-status-crosscheck-solid absolute top-1.5 right-1.5 size-1.5 rounded-full"
                />
              ) : null}
            </Button>
          </TooltipTrigger>
          <TooltipContent side="left">Decision Trace</TooltipContent>
        </Tooltip>

        <span className="text-muted-foreground mt-auto" aria-hidden="true">
          <PanelRightOpen className="size-3.5 opacity-60" />
        </span>
      </aside>
    );
  }

  return (
    <aside
      aria-label="Evidence inspector"
      data-slot="right-inspector-pane"
      data-open="true"
      data-mode="desktop"
      tabIndex={-1}
      onKeyDown={handleAsideKeyDown}
      className={cn(
        "border-border bg-background flex h-full w-[380px] shrink-0 flex-col border-l outline-none xl:w-[400px] 2xl:w-[420px]",
        className,
      )}
    >
      <InspectorPaneBody
        open={open}
        tab={tab}
        activeCitation={activeCitation}
        activeTraceMessageId={activeTraceMessageId}
        streamingTraceMessageId={streamingTraceMessageId}
        streamingTraceSteps={streamingTraceSteps}
        isTraceStreaming={isTraceStreaming}
        workspaceId={workspaceId}
        onClose={onClose}
        onTabChange={onTabChange}
      />
    </aside>
  );
}
