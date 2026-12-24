export interface DocumentInspectorRouteProps {
  params: Promise<{ documentId: string }>;
}

export default async function DocumentInspectorPage({ params }: DocumentInspectorRouteProps) {
  const { documentId } = await params;

  return (
    <div className="mx-auto max-w-4xl px-6 py-10">
      <h1 className="text-foreground text-xl font-semibold tracking-tight">Document Inspector</h1>
      <p className="text-muted-foreground mt-2 max-w-prose text-sm leading-relaxed">
        Side-by-side original page viewer and synced extracted Markdown connect here for document{" "}
        <code className="bg-muted rounded px-1.5 py-0.5 font-mono text-xs">{documentId}</code>.
      </p>
    </div>
  );
}
