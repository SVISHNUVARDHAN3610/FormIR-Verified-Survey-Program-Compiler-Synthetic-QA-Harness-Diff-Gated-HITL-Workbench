"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

export function Header() {
  const pathname = usePathname();
  return (
    <header className="topbar">
      <div className="topbar-content">
        <Link href="/" className="brand" aria-label="FormIR home">
          <span className="brand-icon" aria-hidden="true">{"{}"}</span>
          <span>FormIR</span>
        </Link>
        <nav aria-label="Primary">
          <Link href="/" aria-current={pathname === "/" ? "page" : undefined}>Workbench</Link>
          <Link href="/evals" aria-current={pathname === "/evals" ? "page" : undefined}>Evaluations</Link>
        </nav>
      </div>
    </header>
  );
}
