import Link from "next/link";
import { FileQuestion } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Card, CardDescription, CardFooter, CardHeader, CardTitle } from "@/components/ui/card";

export default function NotFound() {
  return (
    <main className="bg-background flex min-h-screen items-center justify-center p-6">
      <Card className="w-full max-w-md">
        <CardHeader>
          <div className="bg-status-not-found-bg text-status-not-found-fg mb-2 inline-flex size-10 items-center justify-center rounded-xl">
            <FileQuestion className="size-5" aria-hidden="true" />
          </div>
          <CardTitle className="flex items-baseline gap-2">
            <span>Page not found</span>
            <span className="text-muted-foreground font-mono text-sm font-medium tabular-nums">
              404
            </span>
          </CardTitle>
          <CardDescription>
            The requested route does not exist or may have been removed. Return to the main
            workspace to continue inspecting documents.
          </CardDescription>
        </CardHeader>
        <CardFooter>
          <Button asChild>
            <Link href="/">Return to Provena</Link>
          </Button>
        </CardFooter>
      </Card>
    </main>
  );
}
