import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Provena",
  description: "Document intelligence and multi-document verification workbench.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
