import { apiDownload, apiRequest, type ApiDownloadResult } from "../client";
import type { components, paths } from "../generated/schema";
import { streamChatQuery, type ChatQueryInput, type StreamChatQueryOptions } from "../sse";

export type ConversationListQuery =
  paths["/api/v1/workspaces/{workspace_id}/conversations"]["get"]["parameters"]["query"];
export type ConversationListResponse = components["schemas"]["ConversationListResponse"];
export type ConversationResponse = components["schemas"]["ConversationResponse"];
export type ConversationCreateRequest = components["schemas"]["ConversationCreateRequest"];
export type ConversationUpdateRequest = components["schemas"]["ConversationUpdateRequest"];
export type ConversationDeleteResponse = components["schemas"]["ConversationDeleteResponse"];
export type MessageListQuery =
  paths["/api/v1/conversations/{conversation_id}/messages"]["get"]["parameters"]["query"];
export type MessageListResponse = components["schemas"]["MessageListResponse"];
export type ChatQueryRequest = components["schemas"]["ChatQueryRequest"];
export type MessageStopResponse = components["schemas"]["MessageStopResponse"];
export type MessageTraceResponse = components["schemas"]["MessageTraceResponse"];
export type ExportRequest = components["schemas"]["ExportRequest"];

export { streamChatQuery };
export type { ChatQueryInput, StreamChatQueryOptions };

export function listConversations(
  workspaceId: string,
  query?: ConversationListQuery,
  signal?: AbortSignal,
): Promise<ConversationListResponse> {
  return apiRequest<ConversationListResponse>(
    `/api/v1/workspaces/${encodeURIComponent(workspaceId)}/conversations`,
    { method: "GET", query, signal },
  );
}

export function createConversation(
  workspaceId: string,
  payload: ConversationCreateRequest,
  signal?: AbortSignal,
): Promise<ConversationResponse> {
  return apiRequest<ConversationResponse>(
    `/api/v1/workspaces/${encodeURIComponent(workspaceId)}/conversations`,
    { method: "POST", body: payload, signal },
  );
}

export function updateConversation(
  conversationId: string,
  payload: ConversationUpdateRequest,
  signal?: AbortSignal,
): Promise<ConversationResponse> {
  return apiRequest<ConversationResponse>(
    `/api/v1/conversations/${encodeURIComponent(conversationId)}`,
    { method: "PATCH", body: payload, signal },
  );
}

export function deleteConversation(
  conversationId: string,
  signal?: AbortSignal,
): Promise<ConversationDeleteResponse> {
  return apiRequest<ConversationDeleteResponse>(
    `/api/v1/conversations/${encodeURIComponent(conversationId)}`,
    { method: "DELETE", signal },
  );
}

export function listConversationMessages(
  conversationId: string,
  query?: MessageListQuery,
  signal?: AbortSignal,
): Promise<MessageListResponse> {
  return apiRequest<MessageListResponse>(
    `/api/v1/conversations/${encodeURIComponent(conversationId)}/messages`,
    { method: "GET", query, signal },
  );
}

export function stopMessage(messageId: string, signal?: AbortSignal): Promise<MessageStopResponse> {
  return apiRequest<MessageStopResponse>(`/api/v1/messages/${encodeURIComponent(messageId)}/stop`, {
    method: "POST",
    signal,
  });
}

export function getMessageTrace(
  messageId: string,
  signal?: AbortSignal,
): Promise<MessageTraceResponse> {
  return apiRequest<MessageTraceResponse>(
    `/api/v1/messages/${encodeURIComponent(messageId)}/trace`,
    { method: "GET", signal },
  );
}

export function exportMessage(
  messageId: string,
  payload: ExportRequest,
  signal?: AbortSignal,
): Promise<ApiDownloadResult> {
  return apiDownload(`/api/v1/messages/${encodeURIComponent(messageId)}/export`, {
    method: "POST",
    body: payload,
    signal,
  });
}

export function exportConversation(
  conversationId: string,
  payload: ExportRequest,
  signal?: AbortSignal,
): Promise<ApiDownloadResult> {
  return apiDownload(`/api/v1/conversations/${encodeURIComponent(conversationId)}/export`, {
    method: "POST",
    body: payload,
    signal,
  });
}
