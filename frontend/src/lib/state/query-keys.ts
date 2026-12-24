export const queryKeys = {
  auth: {
    all: () => ["auth"] as const,
    me: () => ["auth", "me"] as const,
  },
  demo: {
    all: () => ["demo"] as const,
    overview: () => ["demo", "overview"] as const,
  },
  workspaces: {
    all: () => ["workspaces"] as const,
    list: () => ["workspaces", "list"] as const,
    detail: (workspaceId: string) => ["workspaces", "detail", workspaceId] as const,
  },
  documents: {
    all: () => ["documents"] as const,
    lists: (workspaceId: string) => ["documents", "list", workspaceId] as const,
    list: (workspaceId: string, params?: Record<string, unknown>) =>
      params
        ? (["documents", "list", workspaceId, params] as const)
        : (["documents", "list", workspaceId] as const),
    pages: (documentId: string) => ["documents", documentId, "pages"] as const,
    pageDetail: (documentId: string, pageNumber: number) =>
      ["documents", documentId, "pages", pageNumber] as const,
    originalUrl: (documentId: string) => ["documents", documentId, "original-url"] as const,
  },
  assets: {
    all: () => ["assets"] as const,
    url: (assetId: string) => ["assets", assetId, "url"] as const,
  },
  chat: {
    all: () => ["chat"] as const,
    conversations: (workspaceId: string, params?: Record<string, unknown>) =>
      params
        ? (["chat", "conversations", workspaceId, params] as const)
        : (["chat", "conversations", workspaceId] as const),
    messages: (conversationId: string, params?: Record<string, unknown>) =>
      params
        ? (["chat", "messages", conversationId, params] as const)
        : (["chat", "messages", conversationId] as const),
    trace: (messageId: string) => ["chat", "trace", messageId] as const,
  },
  evals: {
    all: () => ["evals"] as const,
    datasets: (workspaceId: string) => ["evals", "datasets", workspaceId] as const,
    runs: (datasetId: string) => ["evals", "runs", datasetId] as const,
    runDetail: (runId: string, params?: Record<string, unknown>) =>
      params ? (["evals", "run", runId, params] as const) : (["evals", "run", runId] as const),
    compare: (baselineRunId: string, candidateRunId: string) =>
      ["evals", "compare", baselineRunId, candidateRunId] as const,
  },
  providers: {
    all: () => ["providers"] as const,
    catalog: () => ["providers", "catalog"] as const,
    settings: () => ["providers", "settings"] as const,
    usage: (params?: Record<string, unknown>) =>
      params ? (["providers", "usage", params] as const) : (["providers", "usage"] as const),
  },
} as const;
