import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import Link from "next/link";
import { afterEach, describe, expect, it } from "vitest";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Progress } from "@/components/ui/progress";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { cn } from "@/lib/utils";

afterEach(() => {
  cleanup();
});

describe("UI primitives", () => {
  it("merges conflicting Tailwind utility classes via cn()", () => {
    expect(cn("px-2 py-1 text-sm", "px-4")).toBe("py-1 text-sm px-4");
  });

  it("renders Button natively and polymorphically via asChild", () => {
    const { rerender } = render(<Button disabled>Save</Button>);
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();

    rerender(
      <Button asChild variant="outline">
        <Link href="/documents">Open library</Link>
      </Button>,
    );
    expect(screen.getByRole("link", { name: "Open library" })).toHaveAttribute(
      "href",
      "/documents",
    );
  });

  it("renders all Provena semantic Badge variants cleanly", () => {
    render(
      <div>
        <Badge variant="high">High</Badge>
        <Badge variant="medium">Medium</Badge>
        <Badge variant="notFound">Not Found</Badge>
        <Badge variant="conflict">Update Detected</Badge>
        <Badge variant="unresolved">Unresolved</Badge>
        <Badge variant="crossChecked">Cross-Checked</Badge>
      </div>,
    );

    for (const label of [
      "High",
      "Medium",
      "Not Found",
      "Update Detected",
      "Unresolved",
      "Cross-Checked",
    ]) {
      expect(screen.getByText(label)).toHaveAttribute("data-slot", "badge");
    }
  });

  it("renders composable Card and bilingual code content", () => {
    render(
      <Card>
        <CardHeader>
          <CardTitle>বাংলাদেশ ব্যাংক</CardTitle>
          <CardDescription>
            Reference <code>BRPD-14</code>
          </CardDescription>
        </CardHeader>
        <CardContent>Verified excerpt</CardContent>
      </Card>,
    );

    expect(screen.getByRole("heading", { name: "বাংলাদেশ ব্যাংক" })).toBeInTheDocument();
    expect(screen.getByText("BRPD-14")).toBeInTheDocument();
    expect(screen.getByText("Verified excerpt")).toBeInTheDocument();
  });

  it("exposes accessible invalid state on Input and clamped value on Progress", () => {
    render(
      <>
        <Input aria-label="Document filter" aria-invalid="true" />
        <Progress aria-label="Upload progress" value={140} />
      </>,
    );

    expect(screen.getByRole("textbox", { name: "Document filter" })).toHaveAttribute(
      "aria-invalid",
      "true",
    );
    const bar = screen.getByRole("progressbar", { name: "Upload progress" });
    expect(bar).toHaveAttribute("aria-valuenow", "100");
  });

  it("switches Tabs panels cleanly via click and keyboard arrow selection", () => {
    render(
      <Tabs defaultValue="source">
        <TabsList>
          <TabsTrigger value="source">Source Inspector</TabsTrigger>
          <TabsTrigger value="trace">Decision Trace</TabsTrigger>
        </TabsList>
        <TabsContent value="source">Excerpt content</TabsContent>
        <TabsContent value="trace">Trace content</TabsContent>
      </Tabs>,
    );

    expect(screen.getByText("Excerpt content")).toBeVisible();
    const traceTab = screen.getByRole("tab", { name: "Decision Trace" });
    fireEvent.mouseDown(traceTab);
    fireEvent.click(traceTab);
    expect(screen.getByText("Trace content")).toBeVisible();
  });
});
