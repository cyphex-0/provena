import { apiRequest } from "../client";
import type { components } from "../generated/schema";

export type SessionResponse = components["schemas"]["SessionResponse"];
export type RegisterRequest = components["schemas"]["RegisterRequest"];
export type RegisterResponse = components["schemas"]["RegisterResponse"];
export type LoginRequest = components["schemas"]["LoginRequest"];
export type LoginResponse = components["schemas"]["LoginResponse"];
export type LogoutResponse = components["schemas"]["LogoutResponse"];
export type MeResponse = components["schemas"]["MeResponse"];

export function bootstrapSession(signal?: AbortSignal): Promise<SessionResponse> {
  return apiRequest<SessionResponse>("/api/v1/auth/session", {
    method: "POST",
    signal,
    skipAuthRecovery: true,
  });
}

export function registerAccount(
  payload: RegisterRequest,
  signal?: AbortSignal,
): Promise<RegisterResponse> {
  return apiRequest<RegisterResponse>("/api/v1/auth/register", {
    method: "POST",
    body: payload,
    signal,
  });
}

export function loginAccount(payload: LoginRequest, signal?: AbortSignal): Promise<LoginResponse> {
  return apiRequest<LoginResponse>("/api/v1/auth/login", {
    method: "POST",
    body: payload,
    signal,
    skipAuthRecovery: true,
  });
}

export function logoutAccount(signal?: AbortSignal): Promise<LogoutResponse> {
  return apiRequest<LogoutResponse>("/api/v1/auth/logout", {
    method: "POST",
    signal,
    skipAuthRecovery: true,
  });
}

export function getMe(signal?: AbortSignal): Promise<MeResponse> {
  return apiRequest<MeResponse>("/api/v1/auth/me", {
    method: "GET",
    signal,
  });
}
