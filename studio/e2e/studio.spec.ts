import { test, expect } from "@playwright/test";
import { currentToken } from "./session";
test("authenticated real compute, inspection, analytics and theme", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: "Your compute. Under control." }),
  ).toBeVisible();
  await page.getByLabel("Session token").fill(currentToken());
  await page
    .getByRole("button", { name: "Connect to local dispatcher" })
    .click();
  await expect(
    page.getByRole("heading", { name: "Overview", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Job ledger", exact: true }),
  ).toBeVisible();
  await page.getByRole("button", { name: "+ Submit job", exact: true }).click();
  await page.getByLabel("Workload parameters (JSON)").fill('{"limit":10}');
  const submission = page.waitForResponse(
    (r) => r.url().endsWith("/api/jobs") && r.request().method() === "POST",
  );
  await page.getByRole("button", { name: "Submit computation" }).click();
  const jobId = (await (await submission).json()).id;
  await expect(page.getByRole("status")).toContainText("Submitted");
  await page.getByRole("button", { name: "04Execution Monitor" }).click();
  const row = page.locator("tbody tr").filter({ hasText: jobId.slice(0, 12) });
  await expect(row.getByText("SUCCEEDED", { exact: true })).toBeVisible({
    timeout: 15000,
  });
  await row.getByRole("button", { name: "Result", exact: true }).click();
  await expect(page.locator("pre")).toContainText("primes");
  await row.getByRole("button", { name: "Provenance", exact: true }).click();
  await expect(page.locator("pre")).toContainText("spec_sha256");
  await expect(page.locator("pre")).toContainText("attempt_history");
  await page.getByRole("button", { name: "06Performance Analytics" }).click();
  await expect(
    page.getByRole("heading", {
      name: "Attempt latency distribution · seconds",
    }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Light mode" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  await page.screenshot({ path: "test-results/studio.png", fullPage: true });
  expect(errors).toEqual([]);
});
test("invalid token shows an actionable authentication error", async ({
  page,
}) => {
  await page.goto("/");
  await page
    .getByLabel("Session token")
    .fill("an-invalid-token-with-at-least-32-characters");
  await page
    .getByRole("button", { name: "Connect to local dispatcher" })
    .click();
  await expect(page.getByRole("alert")).toContainText("UNAUTHORIZED");
});
