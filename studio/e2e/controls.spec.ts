import { test, expect } from "@playwright/test";
import { currentToken } from "./session";
async function login(page: any) {
  await page.goto("/");
  await page.getByLabel("Session token").fill(currentToken());
  await page
    .getByRole("button", { name: "Connect to local dispatcher" })
    .click();
  await expect(
    page.getByRole("heading", { name: "Overview", exact: true }),
  ).toBeVisible();
}

test("settings, artifact input, array download, queue and worker records", async ({
  page,
}) => {
  await login(page);
  await page.getByRole("button", { name: "09Settings & Security" }).click();
  await page.getByLabel("Scheduler policy").selectOption("priority");
  await page.getByRole("button", { name: "Save workspace settings" }).click();
  await expect(page.getByRole("status")).toContainText("settings saved");
  await page.getByRole("button", { name: "07Artifact Explorer" }).click();
  await page.getByLabel("Artifact format").selectOption("npy");
  await page.getByLabel("Values as JSON").fill("[2,4,6]");
  const imported = page.waitForResponse(
    (r) =>
      r.url().endsWith("/api/artifacts") && r.request().method() === "POST",
  );
  await page.getByRole("button", { name: "Import values" }).click();
  const hash = (await (await imported).json()).sha256;
  await expect(page.getByRole("status")).toContainText("imported");
  await page.getByRole("button", { name: "Verify & preview" }).first().click();
  await expect(page.locator("pre")).toContainText("preview");
  const download = page.waitForEvent("download");
  await page
    .getByRole("button", { name: "Download", exact: true })
    .first()
    .click();
  expect((await download).suggestedFilename()).toMatch(/\.(npy|json)$/);
  await page.getByRole("button", { name: "+ Submit job", exact: true }).click();
  await page.getByLabel("Workload", { exact: true }).selectOption("statistics");
  await page.getByLabel("Workload parameters (JSON)").fill("{}");
  await page
    .getByLabel("Input artifact references")
    .fill(JSON.stringify({ values: hash }));
  await page.getByRole("button", { name: "Submit computation" }).click();
  await expect(page.getByRole("status")).toContainText("Submitted");
  await page.getByRole("button", { name: "04Execution Monitor" }).click();
  await expect(
    page.getByRole("heading", { name: "Execution timeline", exact: true }),
  ).toBeVisible();
  await expect(page.locator("tbody .badge.succeeded").first()).toBeVisible({
    timeout: 15000,
  });
  await page.getByRole("button", { name: "05Worker Management" }).click();
  await expect(
    page.getByRole("heading", { name: "Worker identity and observations" }),
  ).toBeVisible();
  await expect(
    page.getByRole("table").getByText("EXITED").first(),
  ).toBeVisible();
  await page.getByRole("button", { name: "03Queue Explorer" }).click();
  await expect(
    page.getByRole("heading", { name: /Admission gates/ }),
  ).toBeVisible();
});

test("mobile layout, keyboard navigation, and malformed parameters", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await login(page);
  await expect(page.locator("body")).toHaveJSProperty("scrollWidth", 390);
  await page.getByRole("button", { name: "+ Submit job", exact: true }).click();
  await page.getByLabel("Workload parameters (JSON)").fill("{broken");
  await page.getByRole("button", { name: "Submit computation" }).click();
  await expect(page.getByRole("status")).toContainText("SyntaxError");
  await page.getByLabel("Workload parameters (JSON)").focus();
  await page.keyboard.press("Tab");
  await expect(
    page.getByRole("button", { name: "Submit computation" }),
  ).toBeFocused();
});

test("session rotation invalidates the old credential and keeps current browser connected", async ({
  page,
}) => {
  const token = currentToken();
  await login(page);
  await page.getByRole("button", { name: "09Settings & Security" }).click();
  const response = page.waitForResponse((r) =>
    r.url().endsWith("/api/session/rotate"),
  );
  await page.getByRole("button", { name: "Rotate session token" }).click();
  const next = (await (await response).json()).token;
  await expect(page.getByRole("status")).toContainText("rotated");
  const old = await page.request.get("/api/health", {
    headers: { Authorization: `Bearer ${token}` },
  });
  expect(old.status()).toBe(401);
  const current = await page.request.get("/api/health", {
    headers: { Authorization: `Bearer ${next}` },
  });
  expect((await current.json()).ok).toBe(true);
});
