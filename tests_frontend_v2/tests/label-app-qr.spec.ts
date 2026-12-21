import { test, expect } from "./fixtures";
import { createSpoolViaModal, navTab, openApp, unique } from "./helpers";

/**
 * QR codes that open the FiloQ phone app. A design whose QR element uses the
 * "FiloQ app" encoding gives each printed spool a code of its own, linked to the
 * spool as a tag of format `qr`; printing the label again reuses it.
 */

const spool = {
  vendorName: unique("AppQrVendor"),
  filamentName: unique("AppQrFilament"),
  locationName: unique("AppQrShelf"),
};
const designName = unique("AppQr");

const design = {
  format: "filoq-label-designs",
  version: 1,
  designs: [
    {
      name: designName,
      kind: "spool",
      label: { w: 50, h: 30 },
      elements: [{ id: "q", type: "qr", x: 2, y: 2, size: 24, ec: "H", encoding: "app", logo: false }],
      layout: { mode: "image", exportFormat: "png" },
    },
  ],
};

test.describe.configure({ mode: "serial" });

test.afterAll(async ({ browser }) => {
  const page = await browser.newPage();
  try {
    await page.addInitScript(() => window.localStorage.setItem("PARAGLIDE_LOCALE", "en"));
    await openApp(page);
    await navTab(page, "Labels", "Labels | FiloQ Spoolman");
    const select = page.getByLabel("Select label design");
    if ((await select.locator(`option:text-is("${designName}")`).count()) > 0) {
      await select.selectOption({ label: designName });
      page.once("dialog", (dialog) => dialog.accept());
      await page.getByRole("button", { name: "Delete", exact: true }).click();
      await expect(select.locator(`option:text-is("${designName}")`)).toHaveCount(0);
    }
  } finally {
    await page.close();
  }
});

test("a FiloQ app QR code is linked to the spool once and reused", async ({ page }) => {
  await openApp(page);
  await createSpoolViaModal(page, spool);

  const qrTags = async () => {
    const res = await page.request.get(`/api/v1/spool?filament.name=${encodeURIComponent(spool.filamentName)}`);
    expect(res.ok()).toBeTruthy();
    const [s] = (await res.json()) as { tags: { uid: string; format?: string }[] }[];
    return s.tags.filter((t) => t.format === "qr");
  };
  expect(await qrTags()).toHaveLength(0);

  await navTab(page, "Labels", "Labels | FiloQ Spoolman");
  await test.step("import a design whose QR opens the FiloQ app", async () => {
    await page.getByRole("button", { name: "Export / Import" }).click();
    await page.getByTestId("label-import-file").setInputFiles({
      name: "app-qr.filoq-labels.json",
      mimeType: "application/json",
      buffer: Buffer.from(JSON.stringify(design)),
    });
    await page.getByRole("dialog").getByRole("button", { name: "Import 1 design" }).click();
    await expect(page.getByPlaceholder("Design name")).toHaveValue(designName);
  });

  await test.step("the QR element offers the FiloQ app encoding", async () => {
    // Selecting the element on the canvas opens its inspector.
    await page
      .locator(".konvajs-content canvas")
      .first()
      .click({ position: { x: 40, y: 40 } });
    await expect(page.getByLabel("QR code link")).toHaveValue("app");
    await expect(page.getByText(/opens the spool in the FiloQ app/)).toBeVisible();
  });

  await page.getByRole("button", { name: "Print", exact: true }).click();
  await page.getByPlaceholder("Search spools...").fill(spool.filamentName);
  await page.getByRole("checkbox", { name: new RegExp(spool.filamentName) }).check();

  const save = async () => {
    const download = page.waitForEvent("download");
    await page.getByRole("button", { name: "Save as PNG" }).click();
    await download;
  };

  await test.step("saving the label links a code", async () => {
    await save();
    await expect.poll(qrTags).toHaveLength(1);
    expect((await qrTags())[0].uid).toMatch(/^[0-9A-F]{16}$/);
  });

  await test.step("saving it again reuses the code", async () => {
    const [first] = await qrTags();
    await save();
    const tags = await qrTags();
    expect(tags).toHaveLength(1);
    expect(tags[0].uid).toBe(first.uid);
  });
});
