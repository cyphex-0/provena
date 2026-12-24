import { apiRequest } from "../client";
import type { components } from "../generated/schema";

export type DemoOverviewResponse = components["schemas"]["DemoOverviewResponse"];

export function getDemoOverview(signal?: AbortSignal): Promise<DemoOverviewResponse> {
  return apiRequest<DemoOverviewResponse>("/api/v1/demo", {
    method: "GET",
    signal,
  });
}
