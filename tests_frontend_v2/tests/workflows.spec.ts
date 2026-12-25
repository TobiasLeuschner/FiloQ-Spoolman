import { randomBytes } from "node:crypto";
import { APIRequestContext, Locator } from "@playwright/test";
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

/**
 * Fields side by side in a settings grid: their controls start at the same height, also when
 * one label wraps onto a second line. Returns what is out of line.
 */
async function misaligned(scope: Locator): Promise<string[]> {
  return scope.locator(".wf-grid").evaluateAll((grids) => {
    const out: string[] = [];
    for (const grid of grids) {
      const fields = [...grid.children].filter(
        (c) => c.classList.contains("wf-field") && !c.classList.contains("wf-wide"),
      ) as HTMLElement[];
      const rows = new Map<number, number[]>();
      for (const f of fields) {
        if (f.children.length > 4) out.push(`${f.innerText.split("\n")[0]}: ${f.children.length} parts`);
        const label = f.querySelector(":scope > .wf-label");
        const control = label?.nextElementSibling as HTMLElement | null;
        if (!label || !control) continue;
        const row = Math.round(f.getBoundingClientRect().top);
        rows.set(row, [...(rows.get(row) ?? []), Math.round(control.getBoundingClientRect().top)]);
      }
      for (const tops of rows.values()) {
        if (Math.max(...tops) - Math.min(...tops) > 1) out.push(`controls at ${tops.join(", ")}`);
      }
    }
    return out;
  });
}

test("every trigger and step can be chosen and its settings used", async ({ page }) => {
  // Opens a fresh editor per entry, some fifty times, and works every setting of it.
  test.setTimeout(600_000);
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await openApp(page);

  const kinds = [
    {
      title: "Choose a trigger",
      open: () => page.getByRole("button", { name: /^(Add trigger|Add another trigger)$/ }).first(),
      card: () => page.locator("article.trigger").last(),
    },
    {
      title: "Choose a step",
      // The top level's button: an "If" step brings buttons of its own, whose picker leaves out "Wait".
      open: () => page.locator(".steps:not(article .steps) > button.add").filter({ hasText: "Add step" }).first(),
      card: () => page.locator(".steps:not(article .steps) > article").last(),
    },
  ];
  // The workflow's options: a long label does not push its field below the one beside it.
  // A narrow window, where the long label wraps.
  await page.setViewportSize({ width: 560, height: 900 });
  await page.goto("/workflows/edit");
  const options = page.locator("section", { hasText: "Options" }).last();
  await expect(options.getByText("Longest run (seconds)")).toBeVisible();
  expect(await misaligned(options), "the options line up").toEqual([]);
  await page.setViewportSize({ width: 1280, height: 720 });

  for (const kind of kinds) {
    await page.goto("/workflows/edit");
    await kind.open().click();
    const dialog = page.getByRole("dialog", { name: kind.title });
    const count = await dialog.locator("button.item").count();
    expect(count).toBeGreaterThan(5);

    for (let i = 0; i < count; i++) {
      await page.goto("/workflows/edit");
      await kind.open().click();
      const entry = dialog.locator("button.item").nth(i);
      const label = await entry.locator(".label").innerText();
      await entry.click();
      await expect(dialog, `“${label}” closes the picker`).toBeHidden();
      const card = kind.card();
      await expect(card, `“${label}” is added`).toBeVisible();

      // Every choice of every drop-down, which also shows the settings that depend on it.
      const selects = card.locator(".body select");
      for (let n = 0; n < (await selects.count()); n++) {
        const select = selects.nth(n);
        if (!(await select.isVisible()) || (await select.isDisabled())) continue;
        const values = await select
          .locator("option")
          .evaluateAll((os) => os.map((o) => (o as HTMLOptionElement).value));
        for (const value of values) await select.selectOption(value);
        await select.selectOption(values[0]);
      }
      // Text, numbers and switches.
      const inputs = card.locator(".body input:not([type=checkbox]):not([type=radio]):visible, .body textarea:visible");
      for (let n = 0; n < (await inputs.count()); n++) {
        const input = inputs.nth(n);
        if (await input.isDisabled()) continue;
        const type = await input.getAttribute("type");
        await input.fill(type === "number" ? "1" : type === "date" ? "2026-01-01" : type === "time" ? "08:00" : "1");
      }
      const checks = card.locator(".body input[type=checkbox]:visible");
      for (let n = 0; n < (await checks.count()); n++) {
        if (!(await checks.nth(n).isDisabled())) await checks.nth(n).click();
      }
      // The variable list of a text setting inserts a variable.
      const insert = card.getByRole("button", { name: "Insert a variable" }).first();
      if (await insert.isVisible()) {
        await insert.click();
        const vars = page.getByRole("dialog", { name: "Variables" });
        await vars.locator("button.item").first().click();
        await expect(vars).toBeHidden();
      }
      await expect(card, `“${label}” still shows after its settings were used`).toBeVisible();
      expect(await misaligned(card), `the settings of “${label}” line up`).toEqual([]);
      expect(errors, `no script errors with “${label}”`).toEqual([]);
    }
  }
});

test("NFC tags, drying and copies built in the editor do their work", async ({ page, request }) => {
  const vendor = await api<{ id: number }>(request, "POST", "/vendor", { name: unique("WF tag vendor") });
  const filament = await api<{ id: number }>(request, "POST", "/filament", {
    name: unique("WF tag PLA"),
    vendor_id: vendor.id,
    material: "PLA",
    density: 1.24,
    diameter: 1.75,
    weight: 1000,
  });
  const spool = await api<{ id: number }>(request, "POST", "/spool", { filament_id: filament.id });
  const uid = randomBytes(7).toString("hex").toUpperCase();
  let workflowId: number | null = null;
  try {
    await openApp(page);
    await page.goto("/workflows/edit");
    await page.getByRole("button", { name: "Add trigger" }).click();
    await page
      .getByRole("dialog", { name: "Choose a trigger" })
      .getByRole("button", { name: /^Run by hand/ })
      .click();
    await page.locator("article.trigger").getByLabel("Runs on").selectOption("spool");

    const add = page.locator(".steps:not(article .steps) > button.add").filter({ hasText: "Add step" }).first();
    const steps = page.locator(".steps:not(article .steps) > article");
    const pick = async (name: RegExp) => {
      await add.click();
      await page.getByRole("dialog", { name: "Choose a step" }).getByRole("button", { name }).first().click();
      return steps.last();
    };
    const tag = await pick(/^Spool NFC tag/);
    await tag.getByLabel("Tag UID").fill(uid);
    await pick(/^Record drying/);
    const copy = await pick(/^Duplicate spool/);
    await copy.getByLabel("How many").fill("2");

    await page.getByLabel("Name *").fill(unique("NFC and copies"));
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect(page).toHaveURL(/workflows\/edit\?id=\d+/);
    workflowId = Number(new URL(page.url()).searchParams.get("id"));
    await page.getByRole("switch", { name: "On", exact: true }).click();
    await expect(page.getByRole("switch", { name: "On", exact: true })).toHaveAttribute("aria-checked", "true");

    const runs = await api<{ status: string }[]>(request, "POST", `/workflow/${workflowId}/run`, {
      entity_type: "spool",
      entity_ids: [spool.id],
    });
    expect(runs.map((r) => r.status)).toEqual(["success"]);
    const after = await api<{ tags?: { uid: string }[] }>(request, "GET", `/spool/${spool.id}`);
    expect((after.tags ?? []).map((t) => t.uid)).toEqual([uid]);
    const spools = await api<{ id: number }[]>(request, "GET", `/spool?filament.id=${filament.id}`);
    expect(spools).toHaveLength(3);
  } finally {
    if (workflowId !== null) await api(request, "DELETE", `/workflow/${workflowId}`);
    const spools = await api<{ id: number }[]>(request, "GET", `/spool?filament.id=${filament.id}`);
    for (const s of spools) await api(request, "DELETE", `/spool/${s.id}`);
    await api(request, "DELETE", `/filament/${filament.id}`);
    await api(request, "DELETE", `/vendor/${vendor.id}`);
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
