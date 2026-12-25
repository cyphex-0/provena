"use client";

import {
  DndContext,
  KeyboardSensor,
  PointerSensor,
  closestCenter,
  useSensor,
  useSensors,
  type DragEndEvent,
} from "@dnd-kit/core";
import {
  SortableContext,
  arrayMove,
  sortableKeyboardCoordinates,
  useSortable,
  verticalListSortingStrategy,
} from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";
import { ArrowDown, ArrowUp, Check, Clock, GripVertical, Loader2, RotateCcw } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { toast } from "sonner";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader } from "@/components/ui/card";
import { Switch } from "@/components/ui/switch";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import type {
  ProviderCatalogResponse,
  ProviderSettingsResponse,
} from "@/lib/api/endpoints/providers";
import { ApiError } from "@/lib/api/errors";
import { FallbackOrderUpdateSchema, type FallbackRoleGroup } from "@/lib/schemas/providers";
import { cn } from "@/lib/utils";

import {
  FALLBACK_GROUP_META,
  fallbackItemKey,
  formatCooldownDuration,
  getActiveCooldownForModel,
  hasActiveCooldown,
  type CooldownEntry,
  type FallbackItemEntry,
} from "./settings-utils";

export interface FallbackPriorityListProps {
  catalog: ProviderCatalogResponse;
  fallbackPriorities: ProviderSettingsResponse["fallback_priorities"];
  cooldowns: readonly CooldownEntry[];
  isSaving: boolean;
  onSaveOrder: (
    roleGroup: FallbackRoleGroup,
    items: Array<{
      provider_id: string;
      model_id: string;
      priority_order: number;
      is_enabled: boolean;
    }>,
  ) => Promise<void>;
}

interface SortableFallbackRowProps {
  id: string;
  item: FallbackItemEntry;
  index: number;
  total: number;
  providerName: string;
  activeCooldown: { entry: CooldownEntry; remainingSeconds: number } | null;
  disabled: boolean;
  onMove: (index: number, delta: -1 | 1) => void;
  onToggleEnabled: (index: number, enabled: boolean) => void;
}

function SortableFallbackRow({
  id,
  item,
  index,
  total,
  providerName,
  activeCooldown,
  disabled,
  onMove,
  onToggleEnabled,
}: SortableFallbackRowProps) {
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({
    id,
    disabled,
  });

  const style = {
    transform: CSS.Transform.toString(transform),
    transition,
  };

  const switchId = `fallback-toggle-${id.replace(/[^a-zA-Z0-9_-]/g, "_")}`;

  return (
    <li
      ref={setNodeRef}
      style={style}
      data-slot="fallback-row"
      data-dragging={isDragging ? "true" : "false"}
      className={cn(
        "border-border bg-card flex flex-wrap items-center gap-3 rounded-lg border px-3 py-2.5 transition-[background-color,border-color,box-shadow] duration-150 sm:flex-nowrap",
        isDragging && "shadow-popover border-ring relative z-10 select-none",
        !item.is_enabled && "bg-surface-subtle/60 opacity-75",
      )}
    >
      <button
        type="button"
        {...attributes}
        {...listeners}
        disabled={disabled}
        aria-label={`Drag to reorder ${item.model_id}`}
        className="text-muted-foreground hover:text-foreground hover:bg-surface-subtle focus-visible:ring-ring/35 inline-flex size-8 shrink-0 cursor-grab touch-none items-center justify-center rounded-md outline-none focus-visible:ring-2 active:cursor-grabbing disabled:cursor-not-allowed disabled:opacity-40"
      >
        <GripVertical className="size-4" aria-hidden="true" />
      </button>

      <span className="text-muted-foreground w-6 shrink-0 text-center font-mono text-xs font-semibold tabular-nums">
        {index + 1}
      </span>

      <div className="min-w-0 flex-1 space-y-0.5">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-foreground truncate text-sm font-medium">{providerName}</span>
          <span
            className="text-muted-foreground truncate font-mono text-xs"
            translate="no"
            title={item.model_id}
          >
            {item.model_id}
          </span>
        </div>

        {activeCooldown ? (
          <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
            <Badge variant="medium" className="tabular-nums">
              <Clock className="size-3" aria-hidden="true" />
              <span>Cooldown {formatCooldownDuration(activeCooldown.remainingSeconds)}</span>
            </Badge>
            <span className="text-muted-foreground text-[11px] tabular-nums">
              {activeCooldown.entry.failure_count}{" "}
              {activeCooldown.entry.failure_count === 1 ? "failure" : "failures"}
              {activeCooldown.entry.last_error_code
                ? ` · ${activeCooldown.entry.last_error_code}`
                : ""}
            </span>
          </div>
        ) : null}
      </div>

      <div className="ml-auto flex shrink-0 items-center gap-1.5">
        <Button
          type="button"
          variant="outline"
          size="icon-sm"
          disabled={disabled || index === 0}
          onClick={() => onMove(index, -1)}
          aria-label={`Move ${item.model_id} up`}
        >
          <ArrowUp className="size-3.5" aria-hidden="true" />
        </Button>
        <Button
          type="button"
          variant="outline"
          size="icon-sm"
          disabled={disabled || index >= total - 1}
          onClick={() => onMove(index, 1)}
          aria-label={`Move ${item.model_id} down`}
        >
          <ArrowDown className="size-3.5" aria-hidden="true" />
        </Button>

        <div className="ml-1 flex items-center gap-2">
          <Switch
            id={switchId}
            checked={item.is_enabled}
            disabled={disabled}
            aria-label={`Enable fallback ${item.model_id}`}
            onCheckedChange={(checked) => onToggleEnabled(index, checked)}
          />
        </div>
      </div>
    </li>
  );
}

function serializeItems(items: readonly FallbackItemEntry[]): string {
  return JSON.stringify(
    items.map((item, idx) => ({
      provider_id: item.provider_id,
      model_id: item.model_id,
      priority_order: idx,
      is_enabled: item.is_enabled,
    })),
  );
}

export function FallbackPriorityList({
  catalog,
  fallbackPriorities,
  cooldowns,
  isSaving,
  onSaveOrder,
}: FallbackPriorityListProps) {
  const [activeGroup, setActiveGroup] = useState<FallbackRoleGroup>("llm");
  const [draftsByGroup, setDraftsByGroup] = useState<
    Partial<Record<FallbackRoleGroup, FallbackItemEntry[]>>
  >({});
  const [announcement, setAnnouncement] = useState("");
  const [nowMs, setNowMs] = useState<number>(() => Date.now());

  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 5 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  );

  // Tick strictly every 1s while at least one provider cooldown is active; stop immediately when expired.
  useEffect(() => {
    if (!hasActiveCooldown(cooldowns, Date.now())) {
      return;
    }

    const timer = window.setInterval(() => {
      const current = Date.now();
      setNowMs(current);
      if (!hasActiveCooldown(cooldowns, current)) {
        window.clearInterval(timer);
      }
    }, 1000);

    return () => {
      window.clearInterval(timer);
    };
  }, [cooldowns]);

  const providerNameMap = useMemo(() => {
    const map = new Map<string, string>();
    for (const p of catalog.providers) {
      map.set(p.id, p.display_name);
    }
    return map;
  }, [catalog.providers]);

  const savedByGroup = useMemo(() => {
    const map = new Map<FallbackRoleGroup, FallbackItemEntry[]>();
    for (const group of fallbackPriorities) {
      const sorted = [...group.items].sort((a, b) => a.priority_order - b.priority_order);
      map.set(group.role_group as FallbackRoleGroup, sorted);
    }
    return map;
  }, [fallbackPriorities]);

  const handleGroupItemsChange = (group: FallbackRoleGroup, nextItems: FallbackItemEntry[]) => {
    const normalized = nextItems.map((item, idx) => ({ ...item, priority_order: idx }));
    const saved = savedByGroup.get(group) ?? [];
    setDraftsByGroup((prev) => {
      if (serializeItems(normalized) === serializeItems(saved)) {
        const copy = { ...prev };
        delete copy[group];
        return copy;
      }
      return { ...prev, [group]: normalized };
    });
  };

  const handleSave = async (group: FallbackRoleGroup) => {
    const items = draftsByGroup[group];
    if (!items || isSaving) {
      return;
    }
    const payload = {
      role_group: group,
      items: items.map((item, idx) => ({
        provider_id: item.provider_id,
        model_id: item.model_id,
        priority_order: idx,
        is_enabled: item.is_enabled,
      })),
    };
    const parsed = FallbackOrderUpdateSchema.safeParse(payload);
    if (!parsed.success) {
      toast.error(parsed.error.issues[0]?.message ?? "Invalid fallback order.");
      return;
    }

    try {
      await onSaveOrder(group, parsed.data.items);
      setDraftsByGroup((prev) => {
        const copy = { ...prev };
        delete copy[group];
        return copy;
      });
      toast.success("Fallback priority order saved.");
    } catch (error) {
      toast.error(error instanceof ApiError ? error.message : "Could not save fallback order.");
    }
  };

  return (
    <Card data-slot="fallback-priority-list">
      <CardHeader className="gap-1.5">
        <h2 id="fallback-heading" className="text-base leading-snug font-semibold tracking-tight">
          Fallback Priority List
        </h2>
        <CardDescription>
          Drag rows or use arrow buttons to reorder backup providers for automatic rate-limit
          failover. Models in cooldown are temporarily skipped until their timer expires.
        </CardDescription>
      </CardHeader>

      <CardContent className="space-y-4">
        <Tabs
          value={activeGroup}
          onValueChange={(value) => setActiveGroup(value as FallbackRoleGroup)}
        >
          <TabsList className="flex h-auto w-full flex-wrap justify-start gap-1 sm:w-fit">
            {FALLBACK_GROUP_META.map((meta) => (
              <TabsTrigger key={meta.group} value={meta.group}>
                {meta.label}
              </TabsTrigger>
            ))}
          </TabsList>

          {FALLBACK_GROUP_META.map((meta) => {
            const savedItems = savedByGroup.get(meta.group) ?? [];
            const currentItems = draftsByGroup[meta.group] ?? savedItems;
            const isDirty = draftsByGroup[meta.group] !== undefined;
            const ids = currentItems.map(fallbackItemKey);

            const handleDragEnd = (event: DragEndEvent) => {
              const { active, over } = event;
              if (!over || active.id === over.id) {
                return;
              }
              const oldIndex = ids.indexOf(String(active.id));
              const newIndex = ids.indexOf(String(over.id));
              if (oldIndex < 0 || newIndex < 0) {
                return;
              }
              const reordered = arrayMove(currentItems, oldIndex, newIndex);
              handleGroupItemsChange(meta.group, reordered);
              setAnnouncement(
                `Moved ${currentItems[oldIndex]?.model_id ?? "provider"} to position ${newIndex + 1} of ${currentItems.length}.`,
              );
            };

            const handleArrowMove = (index: number, delta: -1 | 1) => {
              const target = index + delta;
              if (target < 0 || target >= currentItems.length) {
                return;
              }
              const reordered = arrayMove(currentItems, index, target);
              handleGroupItemsChange(meta.group, reordered);
              setAnnouncement(
                `Moved ${currentItems[index]?.model_id ?? "provider"} to position ${target + 1} of ${currentItems.length}.`,
              );
            };

            return (
              <TabsContent key={meta.group} value={meta.group} className="mt-4 space-y-4">
                <p className="text-muted-foreground text-xs">{meta.description}</p>

                {currentItems.length === 0 ? (
                  <div className="border-border bg-surface-subtle/40 rounded-lg border px-4 py-6 text-center">
                    <p className="text-foreground text-sm font-medium">
                      No fallback models configured
                    </p>
                    <p className="text-muted-foreground mt-1 text-xs">
                      Add enabled {meta.label.toLowerCase()} models to the catalog to enable
                      automatic failover.
                    </p>
                  </div>
                ) : (
                  <DndContext
                    sensors={sensors}
                    collisionDetection={closestCenter}
                    onDragEnd={handleDragEnd}
                  >
                    <SortableContext items={ids} strategy={verticalListSortingStrategy}>
                      <ol
                        className="space-y-2"
                        aria-label={`${meta.label} fallback priority order`}
                      >
                        {currentItems.map((item, idx) => {
                          const id = fallbackItemKey(item);
                          const activeCooldown = getActiveCooldownForModel(
                            cooldowns,
                            item.provider_id,
                            item.model_id,
                            nowMs,
                          );
                          return (
                            <SortableFallbackRow
                              key={id}
                              id={id}
                              item={item}
                              index={idx}
                              total={currentItems.length}
                              providerName={
                                providerNameMap.get(item.provider_id) ?? item.provider_id
                              }
                              activeCooldown={activeCooldown}
                              disabled={isSaving}
                              onMove={handleArrowMove}
                              onToggleEnabled={(rowIdx, enabled) => {
                                const updated = currentItems.map((entry, i) =>
                                  i === rowIdx ? { ...entry, is_enabled: enabled } : entry,
                                );
                                handleGroupItemsChange(meta.group, updated);
                                setAnnouncement(
                                  `${enabled ? "Enabled" : "Disabled"} ${item.model_id}.`,
                                );
                              }}
                            />
                          );
                        })}
                      </ol>
                    </SortableContext>
                  </DndContext>
                )}

                <div className="border-border flex flex-wrap items-center justify-between gap-3 border-t pt-3">
                  <p className="text-muted-foreground text-xs">
                    {isDirty
                      ? "Unsaved priority changes for this role group."
                      : "Order matches saved failover configuration."}
                  </p>
                  <div className="flex items-center gap-2">
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      disabled={!isDirty || isSaving}
                      onClick={() => {
                        setDraftsByGroup((prev) => {
                          const copy = { ...prev };
                          delete copy[meta.group];
                          return copy;
                        });
                        setAnnouncement("Reverted fallback priority changes.");
                      }}
                    >
                      <RotateCcw className="size-3.5" aria-hidden="true" />
                      <span>Revert</span>
                    </Button>
                    <Button
                      type="button"
                      size="sm"
                      disabled={!isDirty || isSaving}
                      onClick={() => {
                        void handleSave(meta.group);
                      }}
                    >
                      {isSaving ? (
                        <Loader2 className="size-3.5 animate-spin" aria-hidden="true" />
                      ) : (
                        <Check className="size-3.5" aria-hidden="true" />
                      )}
                      <span>{isSaving ? "Saving…" : "Save Order"}</span>
                    </Button>
                  </div>
                </div>
              </TabsContent>
            );
          })}
        </Tabs>

        <div role="status" aria-live="polite" className="sr-only">
          {announcement}
        </div>
      </CardContent>
    </Card>
  );
}
