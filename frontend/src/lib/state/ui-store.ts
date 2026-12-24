import { create } from "zustand";

import type { CitationPayload, TraceStepPayload } from "@/lib/schemas/sse";

export type InspectorTab = "source" | "trace";

export interface TurnstileState {
  required: boolean;
  token: string | null;
  error: string | null;
}

export interface PendingStarterPrompt {
  workspaceId: string;
  starterId: string;
  promptText: string;
  badgeType: string;
  isCached: boolean;
}

export interface UiStoreState {
  activeWorkspaceId: string | null;
  activeConversationId: string | null;
  pendingStarterPrompt: PendingStarterPrompt | null;
  sidebarCollapsed: boolean;
  inspectorOpen: boolean;
  inspectorTab: InspectorTab;
  activeCitation: CitationPayload | null;
  activeTraceMessageId: string | null;
  streamingTraceMessageId: string | null;
  streamingTraceSteps: TraceStepPayload[];
  isTraceStreaming: boolean;
  turnstile: TurnstileState;
  setActiveWorkspaceId: (workspaceId: string | null) => void;
  setActiveConversationId: (conversationId: string | null) => void;
  setPendingStarterPrompt: (payload: PendingStarterPrompt | null) => void;
  consumePendingStarterPrompt: () => PendingStarterPrompt | null;
  toggleSidebar: () => void;
  setSidebarCollapsed: (collapsed: boolean) => void;
  openInspector: (tab?: InspectorTab) => void;
  closeInspector: () => void;
  setInspectorTab: (tab: InspectorTab) => void;
  setActiveCitation: (citation: CitationPayload | null) => void;
  selectCitation: (citation: CitationPayload) => void;
  openTraceForMessage: (messageId: string | null) => void;
  setStreamingTraceMessageId: (messageId: string | null) => void;
  setStreamingTraceSteps: (steps: TraceStepPayload[]) => void;
  appendStreamingTraceStep: (step: TraceStepPayload) => void;
  setTraceStreaming: (streaming: boolean) => void;
  clearStreamingTrace: () => void;
  requireTurnstile: () => void;
  setTurnstileToken: (token: string | null) => void;
  setTurnstileError: (error: string | null) => void;
  clearTurnstile: () => void;
  resetUi: () => void;
}

const initialTurnstile: TurnstileState = {
  required: false,
  token: null,
  error: null,
};

/**
 * In-memory Zustand UI state store (no browser persistence — keeps storage strictly
 * isolated to the `bearer` session auth store and avoids SSR hydration mismatches).
 */
export const useUiStore = create<UiStoreState>()((set, get) => ({
  activeWorkspaceId: null,
  activeConversationId: null,
  pendingStarterPrompt: null,
  sidebarCollapsed: false,
  inspectorOpen: false,
  inspectorTab: "source",
  activeCitation: null,
  activeTraceMessageId: null,
  streamingTraceMessageId: null,
  streamingTraceSteps: [],
  isTraceStreaming: false,
  turnstile: initialTurnstile,

  setActiveWorkspaceId: (workspaceId) => set({ activeWorkspaceId: workspaceId }),
  setActiveConversationId: (conversationId) => set({ activeConversationId: conversationId }),
  setPendingStarterPrompt: (payload) => set({ pendingStarterPrompt: payload }),
  consumePendingStarterPrompt: () => {
    const current = get().pendingStarterPrompt;
    if (current !== null) {
      set({ pendingStarterPrompt: null });
    }
    return current;
  },

  toggleSidebar: () => set((state) => ({ sidebarCollapsed: !state.sidebarCollapsed })),
  setSidebarCollapsed: (collapsed) => set({ sidebarCollapsed: collapsed }),

  openInspector: (tab) =>
    set((state) => ({
      inspectorOpen: true,
      inspectorTab: tab ?? state.inspectorTab,
    })),
  closeInspector: () => set({ inspectorOpen: false }),
  setInspectorTab: (tab) => set({ inspectorTab: tab }),

  setActiveCitation: (citation) => set({ activeCitation: citation }),
  selectCitation: (citation) =>
    set({
      activeCitation: citation,
      inspectorOpen: true,
      inspectorTab: "source",
    }),

  openTraceForMessage: (messageId) =>
    set({
      activeTraceMessageId: messageId,
      inspectorOpen: true,
      inspectorTab: "trace",
    }),
  setStreamingTraceMessageId: (messageId) => set({ streamingTraceMessageId: messageId }),
  setStreamingTraceSteps: (steps) => set({ streamingTraceSteps: steps }),
  appendStreamingTraceStep: (step) =>
    set((state) => {
      const next = state.streamingTraceSteps.filter((item) => item.step_order !== step.step_order);
      next.push(step);
      next.sort((a, b) => a.step_order - b.step_order);
      return { streamingTraceSteps: next };
    }),
  setTraceStreaming: (streaming) => set({ isTraceStreaming: streaming }),
  clearStreamingTrace: () =>
    set({ streamingTraceMessageId: null, streamingTraceSteps: [], isTraceStreaming: false }),

  requireTurnstile: () =>
    set((state) => ({
      turnstile: { ...state.turnstile, required: true },
    })),
  setTurnstileToken: (token) =>
    set((state) => ({
      turnstile: { ...state.turnstile, token, error: null },
    })),
  setTurnstileError: (error) =>
    set((state) => ({
      turnstile: { ...state.turnstile, error, token: null },
    })),
  clearTurnstile: () => set({ turnstile: initialTurnstile }),

  resetUi: () =>
    set({
      activeWorkspaceId: null,
      activeConversationId: null,
      pendingStarterPrompt: null,
      sidebarCollapsed: false,
      inspectorOpen: false,
      inspectorTab: "source",
      activeCitation: null,
      activeTraceMessageId: null,
      streamingTraceMessageId: null,
      streamingTraceSteps: [],
      isTraceStreaming: false,
      turnstile: initialTurnstile,
    }),
}));
