import type { Metadata } from "next";
import type { ReactNode } from "react";
import { Header } from "@/components/shell/Header";
import "./globals.css";

export const metadata: Metadata = {
  title: "FormIR Workbench",
  description: "Verified survey program compiler, synthetic QA harness, and diff-gated HITL workbench",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body>
        <Header />
        <main className="page-shell">{children}</main>
      </body>
    </html>
  );
}
