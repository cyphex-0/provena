"use client";

import { useSyncExternalStore } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader } from "@/components/ui/card";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import type { ProviderCatalogResponse, UsageResponse } from "@/lib/api/endpoints/providers";
import { formatCostUsd } from "@/lib/utils/format";

import {
  USAGE_WINDOW_OPTIONS,
  formatInteger,
  joinUsageWithProviders,
  type UsageWindow,
} from "./settings-utils";

export interface UsageQuotaPanelProps {
  window: UsageWindow;
  onWindowChange: (nextWindow: UsageWindow) => void;
  usage: UsageResponse | null;
  catalog: ProviderCatalogResponse | null;
  isLoading: boolean;
  isError: boolean;
  onRetry: () => void;
}

interface TooltipPayloadItem {
  name?: string;
  value?: number | string | null;
  color?: string;
  dataKey?: string;
}

interface UsageTooltipProps {
  active?: boolean;
  label?: string | number;
  payload?: readonly TooltipPayloadItem[];
}

function emptySubscribe(): () => void {
  return () => {};
}

function CustomUsageTooltip({ active, label, payload }: UsageTooltipProps) {
  if (!active || !payload || payload.length === 0) {
    return null;
  }

  return (
    <div className="border-border bg-popover text-popover-foreground shadow-popover space-y-1.5 rounded-lg border px-3 py-2 text-xs">
      <p className="font-semibold">{label}</p>
      <div className="space-y-1">
        {payload.map((entry, idx) => (
          <div
            key={`${entry.dataKey ?? idx}`}
            className="flex items-center justify-between gap-4 tabular-nums"
          >
            <span className="text-muted-foreground inline-flex items-center gap-1.5">
              <span
                aria-hidden="true"
                className="inline-block size-2.5 rounded-xs"
                style={{ backgroundColor: entry.color ?? "var(--chart-1)" }}
              />
              <span>{entry.name}</span>
            </span>
            <span className="font-mono font-medium">
              {typeof entry.value === "number" ? formatInteger(entry.value) : "—"}
            </span>
          </div>
        ))}
      </div>
    </div>
  );
}

export function UsageQuotaPanel({
  window: selectedWindow,
  onWindowChange,
  usage,
  catalog,
  isLoading,
  isError,
  onRetry,
}: UsageQuotaPanelProps) {
  const isMounted = useSyncExternalStore(
    emptySubscribe,
    () => true,
    () => false,
  );

  const rows = usage ? joinUsageWithProviders(usage, catalog) : [];
  const totalTokens = usage ? usage.totals.input_tokens + usage.totals.output_tokens : 0;

  return (
    <Card data-slot="usage-quota-panel">
      <CardHeader className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div className="space-y-1">
          <h2 id="usage-heading" className="text-base leading-snug font-semibold tracking-tight">
            Usage &amp; Quota
          </h2>
          <CardDescription>
            Aggregated request counts, token volume, rate-limit failover events, and estimated spend
            per provider.
          </CardDescription>
        </div>

        <div className="w-full shrink-0 sm:w-40">
          <label htmlFor="usage-window-select" className="sr-only">
            Time range
          </label>
          <Select
            value={selectedWindow}
            onValueChange={(value) => onWindowChange(value as UsageWindow)}
          >
            <SelectTrigger id="usage-window-select" size="sm" className="w-full">
              <SelectValue placeholder="Select window…" />
            </SelectTrigger>
            <SelectContent>
              {USAGE_WINDOW_OPTIONS.map((option) => (
                <SelectItem key={option.value} value={option.value}>
                  {option.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
      </CardHeader>

      <CardContent className="space-y-5">
        {isLoading ? (
          <div className="space-y-4" aria-busy="true" aria-label="Loading usage metrics">
            <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
              <Skeleton className="h-18 w-full" />
              <Skeleton className="h-18 w-full" />
              <Skeleton className="h-18 w-full" />
              <Skeleton className="h-18 w-full" />
            </div>
            <Skeleton className="h-60 w-full" />
            <Skeleton className="h-36 w-full" />
          </div>
        ) : isError ? (
          <div className="border-status-unresolved-border bg-status-unresolved-bg text-status-unresolved-fg flex flex-col items-start gap-3 rounded-lg border px-4 py-4 text-xs sm:flex-row sm:items-center sm:justify-between">
            <p>Could not load provider usage metrics for the selected time window.</p>
            <Button type="button" variant="outline" size="sm" onClick={onRetry}>
              Retry Usage
            </Button>
          </div>
        ) : !usage || (usage.totals.requests === 0 && rows.length === 0) ? (
          <div className="border-border bg-surface-subtle/40 rounded-lg border px-4 py-8 text-center">
            <p className="text-foreground text-sm font-medium">No usage recorded yet</p>
            <p className="text-muted-foreground mt-1 text-xs">
              Requests, token counts, failover events, and cost estimates will appear here after
              running queries or ingesting documents.
            </p>
          </div>
        ) : (
          <>
            <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
              <div className="border-border bg-surface-subtle/40 rounded-lg border px-3.5 py-3">
                <p className="text-muted-foreground text-xs">Requests</p>
                <p className="text-foreground mt-1 font-mono text-lg font-semibold tabular-nums">
                  {formatInteger(usage.totals.requests)}
                </p>
              </div>
              <div className="border-border bg-surface-subtle/40 rounded-lg border px-3.5 py-3">
                <p className="text-muted-foreground text-xs">Total Tokens</p>
                <p className="text-foreground mt-1 font-mono text-lg font-semibold tabular-nums">
                  {formatInteger(totalTokens)}
                </p>
                <p className="text-muted-foreground mt-0.5 font-mono text-[11px] tabular-nums">
                  {formatInteger(usage.totals.input_tokens)} in ·{" "}
                  {formatInteger(usage.totals.output_tokens)} out
                </p>
              </div>
              <div className="border-border bg-surface-subtle/40 rounded-lg border px-3.5 py-3">
                <p className="text-muted-foreground text-xs">Failover Events</p>
                <p className="text-foreground mt-1 font-mono text-lg font-semibold tabular-nums">
                  {formatInteger(usage.totals.failover_count)}
                </p>
              </div>
              <div className="border-border bg-surface-subtle/40 rounded-lg border px-3.5 py-3">
                <p className="text-muted-foreground text-xs">Estimated Cost</p>
                <p className="text-foreground mt-1 font-mono text-lg font-semibold tabular-nums">
                  {formatCostUsd(usage.totals.estimated_cost_usd)}
                </p>
              </div>
            </div>

            {isMounted ? (
              <div
                role="img"
                aria-label="Bar chart showing requests, rate-limited events, and failovers per provider."
                className="h-64 w-full min-w-0"
              >
                <ResponsiveContainer width="100%" height="100%" minWidth={0}>
                  <BarChart
                    data={rows}
                    margin={{ top: 8, right: 16, left: -8, bottom: 8 }}
                    barGap={4}
                  >
                    <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="var(--border)" />
                    <XAxis
                      dataKey="display_name"
                      tick={{ fill: "var(--muted-foreground)", fontSize: 12 }}
                      axisLine={{ stroke: "var(--border)" }}
                      tickLine={false}
                    />
                    <YAxis
                      allowDecimals={false}
                      tick={{ fill: "var(--muted-foreground)", fontSize: 12 }}
                      axisLine={false}
                      tickLine={false}
                    />
                    <Tooltip
                      cursor={{ fill: "var(--surface-subtle)", opacity: 0.7 }}
                      content={<CustomUsageTooltip />}
                    />
                    <Legend wrapperStyle={{ fontSize: 12, paddingTop: 8 }} />
                    <Bar
                      dataKey="requests"
                      name="Requests"
                      fill="var(--chart-1)"
                      radius={[4, 4, 0, 0]}
                      maxBarSize={40}
                    />
                    <Bar
                      dataKey="rate_limited_count"
                      name="Rate limited"
                      fill="var(--chart-4)"
                      radius={[4, 4, 0, 0]}
                      maxBarSize={40}
                    />
                    <Bar
                      dataKey="failover_count"
                      name="Failovers"
                      fill="var(--chart-5)"
                      radius={[4, 4, 0, 0]}
                      maxBarSize={40}
                    />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            ) : (
              <Skeleton className="h-64 w-full" />
            )}

            <div className="border-border overflow-hidden rounded-lg border">
              <Table aria-label="Provider usage breakdown">
                <TableHeader>
                  <TableRow>
                    <TableHead>Provider</TableHead>
                    <TableHead className="text-right">Requests</TableHead>
                    <TableHead className="text-right">Input Tokens</TableHead>
                    <TableHead className="text-right">Output Tokens</TableHead>
                    <TableHead className="text-right">Rate Limits</TableHead>
                    <TableHead className="text-right">Failovers</TableHead>
                    <TableHead className="text-right">Errors</TableHead>
                    <TableHead className="text-right">Est. Cost</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {rows.map((row) => (
                    <TableRow key={row.provider_id}>
                      <TableCell className="text-foreground font-medium">
                        {row.display_name}
                      </TableCell>
                      <TableCell className="text-right font-mono text-xs tabular-nums">
                        {formatInteger(row.requests)}
                      </TableCell>
                      <TableCell className="text-right font-mono text-xs tabular-nums">
                        {formatInteger(row.input_tokens)}
                      </TableCell>
                      <TableCell className="text-right font-mono text-xs tabular-nums">
                        {formatInteger(row.output_tokens)}
                      </TableCell>
                      <TableCell className="text-right font-mono text-xs tabular-nums">
                        {formatInteger(row.rate_limited_count)}
                      </TableCell>
                      <TableCell className="text-right font-mono text-xs tabular-nums">
                        {formatInteger(row.failover_count)}
                      </TableCell>
                      <TableCell className="text-right font-mono text-xs tabular-nums">
                        {formatInteger(row.error_count)}
                      </TableCell>
                      <TableCell className="text-right font-mono text-xs tabular-nums">
                        {formatCostUsd(row.estimated_cost_usd)}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          </>
        )}
      </CardContent>
    </Card>
  );
}
