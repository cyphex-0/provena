import { create } from "zustand";

import type { CitationPayload } from "@/lib/schemas/sse";

export type InspectorTab = "source" | "trace";

export interface TurnstileState {
  required: boolean;
  token: string | null;
  error: string | null;
}

export interface UiStoreState {
  activeWorkspaceId: string | null;
  activeConversationId: string | null;
  sidebarCollapsed: boolean;
  inspectorOpen: boolean;
  inspectorTab: InspectorTab;
  activeCitation: CitationPayload | null;
  turnstile: TurnstileState;
  setActiveWorkspaceId: (workspaceId: string | null) => void;
  setActiveConversationId: (conversationId: string | null) => void;
  toggleSidebar: () => void;
  setSidebarCollapsed: (collapsed: boolean) => void;
  openInspector: (tab?: InspectorTab) => void;
  closeInspector: () => void;
  setInspectorTab: (tab: InspectorTab) => void;
  setActiveCitation: (citation: CitationPayload | null) => void;
  selectCitation: (citation: CitationPayload) => void;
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
export const useUiStore = create<UiStoreState>()((set) => ({
  activeWorkspaceId: null,
  activeConversationId: null,
  sidebarCollapsed: false,
  inspectorOpen: false,
  inspectorTab: "source",
  activeCitation: null,
  turnstile: initialTurnstile,

  setActiveWorkspaceId: (workspaceId) => set({ activeWorkspaceId: workspaceId }),
  setActiveConversationId: (conversationId) => set({ activeConversationId: conversationId }),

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
      sidebarCollapsed: false,
      inspectorOpen: false,
      inspectorTab: "source",
      activeCitation: null,
      turnstile: initialTurnstile,
    }),
}));
