import { expect, test } from "@playwright/test";

test.describe("FormIR Workbench E2E", () => {
  test("clean demo completes all stages and renders verified findings", async ({ page }) => {
    await page.goto("/");
    await expect(page.getByText("Offline mode")).toBeVisible();

    await page.getByRole("combobox").selectOption("clean");
    await page.getByLabel("Attempts").fill("150");
    await page.getByRole("button", { name: /Compile/i }).click();

    await expect(page.getByLabel("Pipeline stages and gates")).toBeVisible();
    await expect(page.getByRole("heading", { name: /Verified findings/i })).toBeVisible({ timeout: 20_000 });
    await expect(page.getByRole("heading", { name: /Synthetic QA summary/i })).toBeVisible();
  });

  test("lint-repaired demo records bounded repair and verifies", async ({ page }) => {
    await page.goto("/");
    await page.getByRole("combobox").selectOption("lint_repaired");
    await page.getByLabel("Attempts").fill("150");
    await page.getByRole("button", { name: /Compile/i }).click();

    await expect(page.getByRole("heading", { name: /Bounded repair history/i })).toBeVisible({ timeout: 20_000 });
    await expect(page.getByRole("heading", { name: /Verified findings/i })).toBeVisible();
  });

  test("ambiguous demo quarantines, blocks invalid edit, verifies valid edit, and approves", async ({ page }) => {
    await page.goto("/");
    await page.getByRole("combobox").selectOption("ambiguous_quarantined");
    await page.getByLabel("Attempts").fill("150");
    await page.getByRole("button", { name: /Compile/i }).click();

    await expect(page.getByRole("heading", { name: "HITL Review" })).toBeVisible({ timeout: 20_000 });
    await expect(page.getByText(/Ambiguity annotations/i)).toBeVisible();

    const editor = page.getByLabel("Edit FormIR candidate");
    const approveBtn = page.getByRole("button", { name: "Approve & Apply" });
    await expect(approveBtn).toBeDisabled();

    const original = await editor.inputValue();
    await editor.fill(original.replace("match Q2 == 1", "match Q2 == 99"));
    await page.getByRole("button", { name: "Edit & Re-Verify" }).click();

    await expect(page.getByText(/VM comparison unavailable/i)).toBeVisible({ timeout: 15_000 });
    await expect(approveBtn).toBeDisabled();

    await editor.fill(original.replace("match Q2 == 1", "match Q2 in [1, 2]"));
    await page.getByRole("button", { name: "Edit & Re-Verify" }).click();

    await expect(approveBtn).toBeEnabled({ timeout: 15_000 });
    await approveBtn.click();

    await expect(page.getByText(/Approved and applied/i)).toBeVisible({ timeout: 15_000 });
    await expect(page.getByRole("heading", { name: /Verified findings/i })).toBeVisible();

    // Reload preserves verified run and approved proposal state from SQLite
    await page.reload();
    await expect(page.getByText(/Approved and applied/i)).toBeVisible({ timeout: 15_000 });
  });

  test("rejecting a proposal promotes regression and skill patch", async ({ page }) => {
    await page.goto("/");
    await page.getByRole("combobox").selectOption("ambiguous_quarantined");
    await page.getByLabel("Attempts").fill("100");
    await page.getByRole("button", { name: /Compile/i }).click();

    await expect(page.getByRole("heading", { name: "HITL Review" })).toBeVisible({ timeout: 20_000 });
    await page.getByRole("button", { name: "Reject & Promote" }).click();
    await page.getByLabel("Rejection reason").fill("Commuter definition needs brief owner clarification");
    await page.getByRole("button", { name: "Confirm rejection" }).click();

    await expect(page.getByText(/Promotion: promoted/i)).toBeVisible({ timeout: 15_000 });
  });

  test("evaluation dashboard renders published dry-run provenance", async ({ page }) => {
    await page.goto("/evals");
    await expect(page.getByRole("heading", { name: "Evaluations" })).toBeVisible();
    await expect(page.getByText(/Synthetic fixture dry-run/i)).toBeVisible({ timeout: 10_000 });
    await expect(page.getByRole("heading", { name: "Four-way ablation" })).toBeVisible();
    await expect(page.getByRole("heading", { name: /Cascading error containment/i })).toBeVisible();
    await expect(page.getByRole("heading", { name: "Judge calibration" })).toBeVisible();
  });
});
