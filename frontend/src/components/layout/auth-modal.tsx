"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Loader2 } from "lucide-react";
import { useState, type FormEvent } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { loginAccount, registerAccount } from "@/lib/api/endpoints/auth";
import { ApiError } from "@/lib/api/errors";
import { AuthLoginSchema, AuthRegisterSchema } from "@/lib/schemas/workspace";
import { authStore } from "@/lib/state/auth-store";
import { queryKeys } from "@/lib/state/query-keys";

import { useWorkbenchShell, type AuthModalTab } from "./workbench-context";

function mapAuthError(error: unknown, fallback: string): string {
  if (error instanceof ApiError) {
    if (error.code === "VALIDATION_ERROR" && error.serverMessage) {
      return error.serverMessage;
    }
    return error.message;
  }
  return fallback;
}

interface AuthModalFormBodyProps {
  initialTab: AuthModalTab;
  onSuccessClose: () => void;
  onPendingChange: (pending: boolean) => void;
}

function AuthModalFormBody({
  initialTab,
  onSuccessClose,
  onPendingChange,
}: AuthModalFormBodyProps) {
  const queryClient = useQueryClient();

  const [activeTab, setActiveTab] = useState<AuthModalTab>(initialTab);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [mergeWorkspaces, setMergeWorkspaces] = useState(false);
  const [fieldErrors, setFieldErrors] = useState<{ email?: string; password?: string }>({});
  const [formError, setFormError] = useState<string | null>(null);

  const registerMutation = useMutation({
    mutationFn: (payload: { email: string; password: string }) => registerAccount(payload),
    onMutate: () => onPendingChange(true),
    onSettled: () => onPendingChange(false),
    onSuccess: (res) => {
      authStore.getState().setSessionToken(res.session_token ?? null);
      const currentSessionId = authStore.getState().user?.sessionId ?? "";
      authStore.getState().setSessionInfo({
        sessionId: currentSessionId,
        userId: res.user_id,
        email: res.email,
        isAnonymous: false,
      });
      setPassword("");
      onSuccessClose();
      void queryClient.invalidateQueries({ queryKey: queryKeys.auth.all() });
      void queryClient.invalidateQueries({ queryKey: queryKeys.workspaces.all() });
      void queryClient.invalidateQueries({ queryKey: queryKeys.chat.all() });
      const migratedTotal = res.migrated_workspaces;
      toast.success(
        migratedTotal > 0
          ? `Account saved. Migrated ${migratedTotal} ${migratedTotal === 1 ? "workspace" : "workspaces"}.`
          : "Account saved. Your progress is now tied to this email.",
      );
    },
    onError: (error) => {
      setFormError(mapAuthError(error, "Could not create your account. Please retry."));
    },
  });

  const loginMutation = useMutation({
    mutationFn: (payload: {
      email: string;
      password: string;
      merge_anonymous_workspaces: boolean;
    }) => loginAccount(payload),
    onMutate: () => onPendingChange(true),
    onSettled: () => onPendingChange(false),
    onSuccess: (res) => {
      authStore.getState().setSessionToken(res.session_token ?? null);
      const currentSessionId = authStore.getState().user?.sessionId ?? "";
      authStore.getState().setSessionInfo({
        sessionId: currentSessionId,
        userId: res.user_id,
        email: res.email,
        isAnonymous: false,
      });
      setPassword("");
      onSuccessClose();
      void queryClient.invalidateQueries({ queryKey: queryKeys.auth.all() });
      void queryClient.invalidateQueries({ queryKey: queryKeys.workspaces.all() });
      void queryClient.invalidateQueries({ queryKey: queryKeys.chat.all() });
      toast.success(
        res.merged_workspaces > 0
          ? `Signed in. Merged ${res.merged_workspaces} ${res.merged_workspaces === 1 ? "workspace" : "workspaces"}.`
          : `Signed in as ${res.email}.`,
      );
    },
    onError: (error) => {
      setFormError(mapAuthError(error, "Could not sign in. Check your credentials and retry."));
    },
  });

  const isPending = registerMutation.isPending || loginMutation.isPending;

  const handleRegisterSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const parsed = AuthRegisterSchema.safeParse({ email, password });
    if (!parsed.success) {
      const nextErrors: { email?: string; password?: string } = {};
      for (const issue of parsed.error.issues) {
        if (issue.path[0] === "email") {
          nextErrors.email = issue.message;
        } else if (issue.path[0] === "password") {
          nextErrors.password = issue.message;
        }
      }
      setFieldErrors(nextErrors);
      setFormError(null);
      return;
    }
    setFieldErrors({});
    setFormError(null);
    registerMutation.mutate(parsed.data);
  };

  const handleLoginSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const parsed = AuthLoginSchema.safeParse({
      email,
      password,
      merge_anonymous_workspaces: mergeWorkspaces,
    });
    if (!parsed.success) {
      const nextErrors: { email?: string; password?: string } = {};
      for (const issue of parsed.error.issues) {
        if (issue.path[0] === "email") {
          nextErrors.email = issue.message;
        } else if (issue.path[0] === "password") {
          nextErrors.password = issue.message;
        }
      }
      setFieldErrors(nextErrors);
      setFormError(null);
      return;
    }
    setFieldErrors({});
    setFormError(null);
    loginMutation.mutate(parsed.data);
  };

  return (
    <Tabs
      value={activeTab}
      onValueChange={(value) => {
        setActiveTab(value as AuthModalTab);
        setFieldErrors({});
        setFormError(null);
      }}
    >
      <TabsList className="grid w-full grid-cols-2">
        <TabsTrigger value="register">Save Progress</TabsTrigger>
        <TabsTrigger value="login">Sign In</TabsTrigger>
      </TabsList>

      <TabsContent value="register" className="pt-4">
        <form onSubmit={handleRegisterSubmit} className="space-y-4" noValidate>
          <div className="space-y-1.5">
            <label htmlFor="auth-register-email" className="text-sm font-medium">
              Email address
            </label>
            <Input
              id="auth-register-email"
              type="email"
              autoComplete="email"
              value={email}
              onChange={(e) => {
                setEmail(e.target.value);
                if (fieldErrors.email) {
                  setFieldErrors((prev) => ({ ...prev, email: undefined }));
                }
              }}
              placeholder="you@example.com"
              aria-invalid={Boolean(fieldErrors.email)}
              disabled={isPending}
            />
            {fieldErrors.email ? (
              <p role="alert" className="text-status-unresolved-fg text-xs">
                {fieldErrors.email}
              </p>
            ) : null}
          </div>

          <div className="space-y-1.5">
            <label htmlFor="auth-register-password" className="text-sm font-medium">
              Password
            </label>
            <Input
              id="auth-register-password"
              type="password"
              autoComplete="new-password"
              value={password}
              onChange={(e) => {
                setPassword(e.target.value);
                if (fieldErrors.password) {
                  setFieldErrors((prev) => ({ ...prev, password: undefined }));
                }
              }}
              placeholder="Minimum 8 characters"
              aria-invalid={Boolean(fieldErrors.password)}
              disabled={isPending}
            />
            {fieldErrors.password ? (
              <p role="alert" className="text-status-unresolved-fg text-xs">
                {fieldErrors.password}
              </p>
            ) : null}
          </div>

          <p className="text-muted-foreground text-xs leading-relaxed">
            Upgrades your current anonymous session and migrates personal workspaces and BYOK
            credentials to this account.
          </p>

          {formError ? (
            <p role="alert" className="text-status-unresolved-fg text-xs">
              {formError}
            </p>
          ) : null}

          <Button type="submit" className="w-full" disabled={isPending}>
            {registerMutation.isPending ? (
              <Loader2 className="size-4 animate-spin" aria-hidden="true" />
            ) : null}
            Create Account & Save Progress
          </Button>
        </form>
      </TabsContent>

      <TabsContent value="login" className="pt-4">
        <form onSubmit={handleLoginSubmit} className="space-y-4" noValidate>
          <div className="space-y-1.5">
            <label htmlFor="auth-login-email" className="text-sm font-medium">
              Email address
            </label>
            <Input
              id="auth-login-email"
              type="email"
              autoComplete="email"
              value={email}
              onChange={(e) => {
                setEmail(e.target.value);
                if (fieldErrors.email) {
                  setFieldErrors((prev) => ({ ...prev, email: undefined }));
                }
              }}
              placeholder="you@example.com"
              aria-invalid={Boolean(fieldErrors.email)}
              disabled={isPending}
            />
            {fieldErrors.email ? (
              <p role="alert" className="text-status-unresolved-fg text-xs">
                {fieldErrors.email}
              </p>
            ) : null}
          </div>

          <div className="space-y-1.5">
            <label htmlFor="auth-login-password" className="text-sm font-medium">
              Password
            </label>
            <Input
              id="auth-login-password"
              type="password"
              autoComplete="current-password"
              value={password}
              onChange={(e) => {
                setPassword(e.target.value);
                if (fieldErrors.password) {
                  setFieldErrors((prev) => ({ ...prev, password: undefined }));
                }
              }}
              placeholder="Enter your password"
              aria-invalid={Boolean(fieldErrors.password)}
              disabled={isPending}
            />
            {fieldErrors.password ? (
              <p role="alert" className="text-status-unresolved-fg text-xs">
                {fieldErrors.password}
              </p>
            ) : null}
          </div>

          <label className="flex cursor-pointer items-start gap-2.5 text-xs leading-relaxed">
            <Checkbox
              checked={mergeWorkspaces}
              onCheckedChange={(checked) => setMergeWorkspaces(checked === true)}
              disabled={isPending}
              className="mt-0.5"
            />
            <span className="text-muted-foreground">
              Merge anonymous workspaces created in this browser into my account.
            </span>
          </label>

          {formError ? (
            <p role="alert" className="text-status-unresolved-fg text-xs">
              {formError}
            </p>
          ) : null}

          <Button type="submit" className="w-full" disabled={isPending}>
            {loginMutation.isPending ? (
              <Loader2 className="size-4 animate-spin" aria-hidden="true" />
            ) : null}
            Sign In
          </Button>
        </form>
      </TabsContent>
    </Tabs>
  );
}

export function AuthModal() {
  const { state, actions } = useWorkbenchShell();
  const [isPending, setIsPending] = useState(false);

  return (
    <Dialog
      open={state.authModalOpen}
      onOpenChange={(open) => {
        if (!open && !isPending) {
          actions.closeAuthModal();
        }
      }}
    >
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Save Progress or Sign In</DialogTitle>
          <DialogDescription>
            Optional email and password account (Argon2id hashed) to keep your personal workspaces
            and encrypted provider keys across devices.
          </DialogDescription>
        </DialogHeader>

        {state.authModalOpen ? (
          <AuthModalFormBody
            key={state.authModalTab}
            initialTab={state.authModalTab}
            onSuccessClose={actions.closeAuthModal}
            onPendingChange={setIsPending}
          />
        ) : null}
      </DialogContent>
    </Dialog>
  );
}
