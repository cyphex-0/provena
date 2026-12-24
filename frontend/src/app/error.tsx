"use client";

import * as React from "react";
import Link from "next/link";
import { AlertTriangle, RotateCcw } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardFooter,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";

interface GlobalErrorProps {
  error: Error & { digest?: string };
  reset: () => void;
}

export default function ErrorBoundary({ error, reset }: GlobalErrorProps) {
  React.useEffect(() => {
    // Log only non-sensitive error metadata; never dump credentials or tokens.
    console.error("Provena route error", { digest: error.digest });
  }, [error.digest]);

  return (
    <main className="bg-background flex min-h-screen items-center justify-center p-6">
      <Card className="w-full max-w-md">
        <CardHeader>
          <div className="bg-status-unresolved-bg text-status-unresolved-fg mb-2 inline-flex size-10 items-center justify-center rounded-xl">
            <AlertTriangle className="size-5" aria-hidden="true" />
          </div>
          <CardTitle>Unable to render this view</CardTitle>
          <CardDescription>
            An unexpected interface error interrupted this request. You can retry the view or return
            to the home workspace.
          </CardDescription>
        </CardHeader>
        {error.digest ? (
          <CardContent>
            <p className="text-muted-foreground text-xs">
              Reference ID:{" "}
              <code className="bg-muted text-foreground rounded px-1.5 py-0.5 tabular-nums">
                {error.digest}
              </code>
            </p>
          </CardContent>
        ) : null}
        <CardFooter className="gap-2">
          <Button onClick={reset}>
            <RotateCcw aria-hidden="true" />
            Try again
          </Button>
          <Button variant="outline" asChild>
            <Link href="/">Return home</Link>
          </Button>
        </CardFooter>
      </Card>
    </main>
  );
}
