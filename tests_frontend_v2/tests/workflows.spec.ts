import { randomBytes } from "node:crypto";
import { APIRequestContext } from "@playwright/test";
import { test, expect } from "./fixtures";
import { navTab, openApp, unique } from "./helpers";

/**
 * Workflows: the editor in the web client, and the case they were built for. A workflow made
 * from the "Tag added → first used and opened at" template, with "Opened at" being a field of
 * the user's own, is tested in the editor (which changes nothing), saved, switched on, and then
 * does its work when a tag is linked to a spool through the API, as the app or a reader would.
 */

const API_BASE = process.env.SPOOLMAN_API_URL ?? `${process.env.SPOOLMAN_BASE_URL ?? "http://localhost:8001"}/api/v1`;

async function api<T>(request: APIRequestContext, method: string, path: string, data?: unknown): Promise<T> {
  const res = await request.fetch(`${API_BASE}${path}`, { method, data });
  expect(res.ok(), `${method} ${path}: ${res.status()} ${await res.text()}`).toBeTruthy();
  return (res.status() === 204 ? null : await res.json()) as T;
}

test("a workflow from a template sets first used and opened at when a tag is added", async ({ page, request }) => {
  const key = `opened_${randomBytes(3).toString("hex")}`;
  const fieldName = unique("Opened at");
  await api(request, "POST", `/field/spool/${key}`, { name: fieldName, field_type: "datetime" });
  const vendor = await api<{ id: number }>(request, "POST", "/vendor", { name: unique("WF vendor") });
  const filament = await api<{ id: number }>(request, "POST", "/filament", {
    name: unique("WF PLA"),
    vendor_id: vendor.id,
    material: "PLA",
    density: 1.24,
    diameter: 1.75,
    weight: 1000,
  });
  const spool = await api<{ id: number }>(request, "POST", "/spool", {
    filament_id: filament.id,
    remaining_weight: 900,
  });
  let workflowId: number | null = null;

  try {
    await openApp(page);
    await navTab(page, "Workflows", "Workflows | FiloQ Spoolman");

    await test.step("start from the template and pick the own field", async () => {
      await page.getByRole("button", { name: "From template" }).first().click();
      const dialog = page.getByRole("dialog", { name: "Start from a template" });
      await dialog.getByRole("button", { name: /first used and opened at/ }).click();
      await page.getByLabel("Which of your fields holds “Opened at”?").selectOption({ label: fieldName });
      await page.getByRole("button", { name: "Continue in the editor" }).click();
      await expect(page.getByRole("heading", { name: "When" })).toBeVisible();
      await expect(page.getByText("NFC tag added to a spool").first()).toBeVisible();
    });

    await test.step("save it", async () => {
      const name = page.getByLabel("Name *");
      await name.fill(unique("NFC first use"));
      await page.getByRole("button", { name: "Save", exact: true }).click();
      await expect(page).toHaveURL(/workflows\/edit\?id=\d+/);
      workflowId = Number(new URL(page.url()).searchParams.get("id"));
      await expect(page.getByText("Version 1")).toBeVisible();
    });

    await test.step("a test run shows the changes and makes none", async () => {
      await page.getByRole("tab", { name: "Test" }).click();
      await page.getByLabel("ID of the spool").fill(String(spool.id));
      await page.getByRole("button", { name: "Test", exact: true }).click();
      await expect(page.getByRole("cell", { name: "first_used" })).toBeVisible();
      await expect(page.getByRole("cell", { name: `extra.${key}` })).toBeVisible();
      const untouched = await api<{ first_used?: string }>(request, "GET", `/spool/${spool.id}`);
      expect(untouched.first_used ?? null).toBeNull();
    });

    await test.step("switched on, it runs when a tag is linked", async () => {
      await page.getByRole("switch", { name: "On" }).click();
      await expect(page.getByRole("switch", { name: "On" })).toHaveAttribute("aria-checked", "true");
      await api(request, "POST", `/spool/${spool.id}/tag`, { uid: randomBytes(4).toString("hex").toUpperCase() });
      await expect
        .poll(
          async () => {
            const s = await api<{ first_used?: string; extra: Record<string, string> }>(
              request,
              "GET",
              `/spool/${spool.id}`,
            );
            return Boolean(s.first_used) && Boolean(s.extra[key]);
          },
          { timeout: 20_000 },
        )
        .toBe(true);
    });

    await test.step("the run is in the history", async () => {
      await page.getByRole("tab", { name: "Runs" }).click();
      await expect(page.getByText("Done").first()).toBeVisible();
    });
  } finally {
    if (workflowId !== null) await request.delete(`${API_BASE}/workflow/${workflowId}`);
    await request.delete(`${API_BASE}/spool/${spool.id}`);
    await request.delete(`${API_BASE}/filament/${filament.id}`);
    await request.delete(`${API_BASE}/vendor/${vendor.id}`);
    await request.delete(`${API_BASE}/field/spool/${key}`);
  }
});

test("a workflow run by hand from the spool it is for", async ({ page, request }) => {
  const vendor = await api<{ id: number }>(request, "POST", "/vendor", { name: unique("WF vendor") });
  const filament = await api<{ id: number }>(request, "POST", "/filament", {
    name: unique("WF PETG"),
    vendor_id: vendor.id,
    material: "PETG",
    density: 1.27,
    diameter: 1.75,
  });
  const spool = await api<{ id: number }>(request, "POST", "/spool", { filament_id: filament.id });
  const name = unique("Mark as used");
  const workflow = await api<{ id: number }>(request, "POST", "/workflow", {
    name,
    enabled: true,
    definition: {
      triggers: [{ id: "t1", type: "manual", config: { entity: "spool" } }],
      actions: [
        {
          id: "s1",
          type: "spool.set_field",
          config: { field: "last_used", value: { mode: "now" }, overwrite: "always" },
        },
      ],
    },
  });

  try {
    await page.goto(`/?sel=spool:${spool.id}`);
    await page.locator(".insp").getByRole("button", { name }).click();
    const dialog = page.getByRole("dialog", { name: `Run “${name}”` });
    await expect(dialog.getByRole("textbox")).toHaveValue(String(spool.id));
    await dialog.getByRole("button", { name: "Run", exact: true }).click();
    await expect(dialog.getByText("Done").first()).toBeVisible();
    const after = await api<{ last_used?: string }>(request, "GET", `/spool/${spool.id}`);
    expect(after.last_used).toBeTruthy();
  } finally {
    await request.delete(`${API_BASE}/workflow/${workflow.id}`);
    await request.delete(`${API_BASE}/spool/${spool.id}`);
    await request.delete(`${API_BASE}/filament/${filament.id}`);
    await request.delete(`${API_BASE}/vendor/${vendor.id}`);
  }
});

test("every entry of the trigger and step pickers can be chosen, presets included", async ({ page }) => {
  // Opens the picker once per entry, some fifty times.
  test.setTimeout(120_000);
  await openApp(page);
  await page.goto("/workflows/edit");
  await expect(page.getByRole("heading", { name: "When" })).toBeVisible();

  for (const [open, title] of [
    [() => page.getByRole("button", { name: /^(Add trigger|Add another trigger)$/ }).first(), "Choose a trigger"],
    // The top level's button: an "If" step brings buttons of its own, whose picker leaves out "Wait".
    [
      () => page.locator(".steps:not(article .steps) > button.add").filter({ hasText: "Add step" }).first(),
      "Choose a step",
    ],
  ] as const) {
    await open().click();
    const dialog = page.getByRole("dialog", { name: title });
    const count = await dialog.locator("button.item").count();
    expect(count).toBeGreaterThan(5);
    await dialog.getByRole("button", { name: "Close" }).click();

    for (let i = 0; i < count; i++) {
      await open().click();
      const entry = dialog.locator("button.item").nth(i);
      const label = await entry.locator(".label").innerText();
      await entry.click();
      await expect(dialog, `“${label}” closes the picker`).toBeHidden();
    }
  }
});

test("a step can be duplicated", async ({ page }) => {
  await openApp(page);
  await page.goto("/workflows/edit");
  const add = page.locator(".steps:not(article .steps) > button.add").filter({ hasText: "Add step" }).first();
  await add.click();
  await page
    .getByRole("dialog", { name: "Choose a step" })
    .getByRole("button", { name: /^Set field/ })
    .first()
    .click();
  const steps = page.locator(".steps:not(article .steps) > article");
  await expect(steps).toHaveCount(1);
  await steps.first().getByRole("button", { name: "Duplicate" }).click();
  await expect(steps).toHaveCount(2);
});
