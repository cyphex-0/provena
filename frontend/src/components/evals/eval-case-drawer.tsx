"use client";

import { useMutation } from "@tanstack/react-query";
import { FileText, Loader2, Lock, Save } from "lucide-react";
import { useMemo, useState } from "react";
import { toast } from "sonner";

import { TraceTimeline } from "@/components/inspector/trace-timeline";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import { Textarea } from "@/components/ui/textarea";
import { patchEvalResult, type EvalResultItem } from "@/lib/api/endpoints/evals";
import { ApiError } from "@/lib/api/errors";
import { EvalResultPatchSchema, RootCauseTagSchema, type RootCauseTag } from "@/lib/schemas/evals";
import { formatCostUsd, formatDurationMs, formatPercent } from "@/lib/utils/format";

import {
  ROOT_CAUSE_OPTIONS,
  formatSourceList,
  getCategoryLabel,
  getResultStatusMeta,
  normalizeTraceSnapshot,
} from "./eval-utils";

export interface EvalCaseDrawerProps {
  result: EvalResultItem | null;
  open: boolean;
  isReadOnly: boolean;
  onOpenChange: (open: boolean) => void;
  onResultUpdated: (updated: EvalResultItem) => void;
}

const MAX_NOTE_CHARS = 2000;

function RootCauseForm({
  result,
  isReadOnly,
  onResultUpdated,
}: {
  result: EvalResultItem;
  isReadOnly: boolean;
  onResultUpdated: (updated: EvalResultItem) => void;
}) {
  const initialTagParsed = RootCauseTagSchema.safeParse(result.root_cause_tag);
  const [tag, setTag] = useState<RootCauseTag>(
    initialTagParsed.success ? initialTagParsed.data : "none",
  );
  const [note, setNote] = useState<string>(result.root_cause_note ?? "");
  const [formError, setFormError] = useState<string | null>(null);

  const saveMutation = useMutation({
    mutationFn: async () => {
      const parsed = EvalResultPatchSchema.safeParse({
        root_cause_tag: tag,
        root_cause_note: note.trim() ? note : null,
      });
      if (!parsed.success) {
        throw new Error(parsed.error.issues[0]?.message ?? "Invalid root-cause note.");
      }
      return patchEvalResult(result.id, {
        root_cause_tag: parsed.data.root_cause_tag,
        root_cause_note: parsed.data.root_cause_note ?? null,
      });
    },
    onSuccess: (updated) => {
      setFormError(null);
      toast.success(`Saved root cause for ${updated.case_code}.`);
      onResultUpdated(updated);
    },
    onError: (err) => {
      setFormError(
        err instanceof ApiError
          ? err.message
          : err instanceof Error
            ? err.message
            : "Could not save root-cause tag.",
      );
    },
  });

  return (
    <section aria-label="Root-cause tagging" className="border-border space-y-3 border-t pt-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-foreground text-xs font-semibold">Root-Cause Tagging</h3>
        {isReadOnly ? (
          <span className="text-muted-foreground inline-flex items-center gap-1 text-[11px]">
            <Lock className="size-3" aria-hidden="true" />
            <span>Read-only</span>
          </span>
        ) : null}
      </div>

      <div className="space-y-3">
        <div className="space-y-1">
          <label
            htmlFor="eval-root-cause-tag"
            className="text-muted-foreground block text-xs font-medium"
          >
            Root Cause Tag
          </label>
          <Select
            value={tag}
            disabled={isReadOnly || saveMutation.isPending}
            onValueChange={(val) => setTag(val as RootCauseTag)}
          >
            <SelectTrigger
              id="eval-root-cause-tag"
              aria-label="Root cause tag"
              className="w-full sm:w-56"
            >
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {ROOT_CAUSE_OPTIONS.map((opt) => (
                <SelectItem key={opt.value} value={opt.value}>
                  {opt.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>

        <div className="space-y-1">
          <div className="flex items-center justify-between gap-2">
            <label
              htmlFor="eval-root-cause-note"
              className="text-muted-foreground block text-xs font-medium"
            >
              Root Cause Note
            </label>
            <span className="text-muted-foreground font-mono text-[11px] tabular-nums">
              {note.length} / {MAX_NOTE_CHARS}
            </span>
          </div>
          <Textarea
            id="eval-root-cause-note"
            value={note}
            maxLength={MAX_NOTE_CHARS}
            disabled={isReadOnly || saveMutation.isPending}
            onChange={(e) => setNote(e.target.value)}
            placeholder="Record OCR, chunking, retrieval, or reasoning notes for this test case."
            className="min-h-20 text-xs"
          />
        </div>

        {formError ? (
          <p role="alert" className="text-status-unresolved-fg text-xs">
            {formError}
          </p>
        ) : null}

        <div className="flex justify-end">
          <Button
            type="button"
            size="sm"
            disabled={isReadOnly || saveMutation.isPending}
            onClick={() => saveMutation.mutate()}
          >
            {saveMutation.isPending ? (
              <Loader2 className="size-3.5 animate-spin" aria-hidden="true" />
            ) : (
              <Save className="size-3.5" aria-hidden="true" />
            )}
            <span>Save Root Cause</span>
          </Button>
        </div>
      </div>
    </section>
  );
}

function SourceChips({
  sources,
  emptyLabel,
}: {
  sources: readonly Record<string, unknown>[];
  emptyLabel: string;
}) {
  const chips = formatSourceList(sources);
  if (chips.length === 0) {
    return <p className="text-muted-foreground text-xs">{emptyLabel}</p>;
  }
  return (
    <div className="flex flex-wrap gap-1.5">
      {chips.map((chip, idx) => (
        <span
          key={`${chip.filename}-${chip.pagesLabel ?? idx}`}
          title={chip.filename}
          translate="no"
          className="border-border bg-surface-subtle text-foreground inline-flex max-w-full items-center gap-1 rounded-full border px-2.5 py-0.5 text-[11px]"
        >
          <FileText className="text-muted-foreground size-3 shrink-0" aria-hidden="true" />
          <span className="truncate">{chip.filename}</span>
          {chip.pagesLabel ? (
            <span className="text-muted-foreground shrink-0 font-mono">{chip.pagesLabel}</span>
          ) : null}
        </span>
      ))}
    </div>
  );
}

export function EvalCaseDrawer({
  result,
  open,
  isReadOnly,
  onOpenChange,
  onResultUpdated,
}: EvalCaseDrawerProps) {
  const traceSteps = useMemo(() => normalizeTraceSnapshot(result?.trace_snapshot ?? []), [result]);

  const statusMeta = result ? getResultStatusMeta(result.status) : null;

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent side="right" className="flex flex-col gap-0 overflow-hidden p-0 sm:max-w-2xl">
        {result ? (
          <>
            <SheetHeader className="border-border shrink-0 space-y-2 border-b px-5 py-4 pr-12">
              <div className="flex flex-wrap items-center gap-2">
                <SheetTitle className="font-mono text-base">{result.case_code}</SheetTitle>
                <Badge variant="outline">{getCategoryLabel(result.category)}</Badge>
                {statusMeta ? <Badge variant={statusMeta.variant}>{statusMeta.label}</Badge> : null}
                {result.should_abstain ? <Badge variant="notFound">Should Abstain</Badge> : null}
                {result.confidence ? (
                  <Badge variant="outline" className="capitalize">
                    {result.confidence.replaceAll("_", " ")}
                  </Badge>
                ) : null}
              </div>
              <SheetDescription className="text-foreground text-sm leading-relaxed">
                {result.question}
              </SheetDescription>
            </SheetHeader>

            <div className="min-h-0 flex-1 space-y-5 overflow-y-auto px-5 py-4">
              <section
                aria-label="Case metrics"
                className="grid grid-cols-2 gap-x-4 gap-y-2.5 text-xs sm:grid-cols-4"
              >
                <div>
                  <p className="text-muted-foreground text-[11px]">Recall</p>
                  <p className="text-foreground font-mono font-semibold tabular-nums">
                    {formatPercent(result.retrieval_recall)}
                  </p>
                </div>
                <div>
                  <p className="text-muted-foreground text-[11px]">Faithfulness</p>
                  <p className="text-foreground font-mono font-semibold tabular-nums">
                    {formatPercent(result.faithfulness)}
                  </p>
                </div>
                <div>
                  <p className="text-muted-foreground text-[11px]">Correctness</p>
                  <p className="text-foreground font-mono font-semibold tabular-nums">
                    {formatPercent(result.answer_correctness)}
                  </p>
                </div>
                <div>
                  <p className="text-muted-foreground text-[11px]">Citation Hit</p>
                  <p className="text-foreground font-mono font-semibold tabular-nums">
                    {formatPercent(result.citation_hit_rate)}
                  </p>
                </div>
                <div>
                  <p className="text-muted-foreground text-[11px]">Inference Latency</p>
                  <p className="text-foreground font-mono font-semibold tabular-nums">
                    {result.inference_latency_ms !== null &&
                    Number.isFinite(result.inference_latency_ms)
                      ? formatDurationMs(result.inference_latency_ms)
                      : "—"}
                  </p>
                </div>
                <div>
                  <p className="text-muted-foreground text-[11px]">Pacing Sleep</p>
                  <p className="text-muted-foreground font-mono tabular-nums">
                    {result.pacing_delay_ms !== null && Number.isFinite(result.pacing_delay_ms)
                      ? formatDurationMs(result.pacing_delay_ms)
                      : "—"}
                  </p>
                </div>
                <div>
                  <p className="text-muted-foreground text-[11px]">Judge Latency</p>
                  <p className="text-muted-foreground font-mono tabular-nums">
                    {result.judge_latency_ms !== null && Number.isFinite(result.judge_latency_ms)
                      ? formatDurationMs(result.judge_latency_ms)
                      : "—"}
                  </p>
                </div>
                <div>
                  <p className="text-muted-foreground text-[11px]">Est. Cost</p>
                  <p className="text-foreground font-mono tabular-nums">
                    {formatCostUsd(result.estimated_cost_usd)}
                  </p>
                </div>
              </section>

              <section className="border-border grid grid-cols-1 gap-4 border-t pt-4 sm:grid-cols-2">
                <div className="space-y-1.5">
                  <h3 className="text-muted-foreground text-xs font-semibold">Expected Answer</h3>
                  <p className="text-foreground text-xs leading-relaxed whitespace-pre-wrap break-words">
                    {result.expected_answer}
                  </p>
                </div>
                <div className="space-y-1.5">
                  <h3 className="text-muted-foreground text-xs font-semibold">Actual Answer</h3>
                  <p className="text-foreground text-xs leading-relaxed whitespace-pre-wrap break-words">
                    {result.actual_answer ?? "No answer recorded yet."}
                  </p>
                </div>
              </section>

              <section className="border-border grid grid-cols-1 gap-4 border-t pt-4 sm:grid-cols-2">
                <div className="space-y-2">
                  <h3 className="text-muted-foreground text-xs font-semibold">Expected Sources</h3>
                  <SourceChips sources={result.expected_sources} emptyLabel="None expected." />
                </div>
                <div className="space-y-2">
                  <h3 className="text-muted-foreground text-xs font-semibold">Retrieved Sources</h3>
                  <SourceChips sources={result.retrieved_sources} emptyLabel="None retrieved." />
                </div>
              </section>

              <section className="border-border space-y-1.5 border-t pt-4">
                <h3 className="text-muted-foreground text-xs font-semibold">Judge Rationale</h3>
                <p className="text-foreground text-xs leading-relaxed whitespace-pre-wrap break-words">
                  {result.judge_rationale ?? "No judge rationale recorded for this case."}
                </p>
              </section>

              <section className="border-border space-y-2 border-t pt-4">
                <h3 className="text-foreground text-xs font-semibold">Decision Trace Replay</h3>
                <TraceTimeline
                  steps={traceSteps}
                  density="compact"
                  totalDurationMs={result.inference_latency_ms ?? undefined}
                  emptyMessage="No trace snapshot was saved for this evaluation result."
                />
              </section>

              <RootCauseForm
                key={result.id}
                result={result}
                isReadOnly={isReadOnly}
                onResultUpdated={onResultUpdated}
              />
            </div>
          </>
        ) : null}
      </SheetContent>
    </Sheet>
  );
}
