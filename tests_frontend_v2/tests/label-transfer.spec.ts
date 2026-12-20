import { readFile } from "node:fs/promises";
import { test, expect } from "./fixtures";
import { navTab, openApp, unique } from "./helpers";

/**
 * Export and import of label designs. A design is downloaded as a JSON file and
 * read back in; the import must only ever add designs, so the original is still
 * there, untouched, next to the imported copy.
 */

const designName = unique("Transfer");
const importedName = `${designName} (2)`;

test.describe.configure({ mode: "serial" });

test.afterAll(async ({ browser }) => {
  const page = await browser.newPage();
  try {
    await page.addInitScript(() =>
      window.localStorage.setItem("PARAGLIDE_LOCALE", "en"),
    );
    await openApp(page);
    await navTab(page, "Labels", "Labels | FiloQ Spoolman");
    const select = page.getByLabel("Select label design");
    for (const name of [designName, importedName]) {
      if ((await select.locator(`option:text-is("${name}")`).count()) === 0)
        continue;
      await select.selectOption({ label: name });
      page.once("dialog", (dialog) => dialog.accept());
      await page.getByRole("button", { name: "Delete", exact: true }).click();
      await expect(select.locator(`option:text-is("${name}")`)).toHaveCount(0);
    }
  } finally {
    await page.close();
  }
});

test("export a label design and import it back as a copy", async ({ page }) => {
  await openApp(page);
  await navTab(page, "Labels", "Labels | FiloQ Spoolman");
  const select = page.getByLabel("Select label design");

  await test.step("create a design to export", async () => {
    await page.getByRole("button", { name: "New", exact: true }).click();
    await page
      .getByRole("dialog")
      .getByRole("button", { name: /^Default/ })
      .click();
    await page.getByPlaceholder("Design name").fill(designName);
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect(
      page.getByRole("button", { name: "Saved", exact: true }),
    ).toBeVisible();
  });

  const file = await test.step("download it as a file", async () => {
    await page.getByRole("button", { name: "Export / Import" }).click();
    const dialog = page.getByRole("dialog", {
      name: "Export & import label designs",
    });
    await expect(
      dialog.getByRole("radio", { name: `This design: ${designName}` }),
    ).toHaveAttribute("aria-checked", "true");
    const download = page.waitForEvent("download");
    await dialog.getByRole("button", { name: "Download file" }).click();
    const path = await (await download).path();
    expect((await download).suggestedFilename()).toMatch(
      /\.filoq-labels\.json$/,
    );

    const text = await readFile(path, "utf8");
    const parsed = JSON.parse(text);
    expect(parsed.format).toBe("filoq-label-designs");
    expect(parsed.designs).toHaveLength(1);
    expect(parsed.designs[0].name).toBe(designName);
    expect(parsed.designs[0]).not.toHaveProperty("id");
    return text;
  });

  await test.step("a file that isn't an export is refused", async () => {
    const dialog = page.getByRole("dialog", {
      name: "Export & import label designs",
    });
    await page.getByTestId("label-import-file").setInputFiles({
      name: "notes.json",
      mimeType: "application/json",
      buffer: Buffer.from('{"hello": "world"}'),
    });
    await expect(dialog.getByRole("alert")).toHaveText(
      "This file doesn't contain any label designs that can be imported.",
    );
  });

  await test.step("import it next to the original", async () => {
    const dialog = page.getByRole("dialog", {
      name: "Export & import label designs",
    });
    await page.getByTestId("label-import-file").setInputFiles({
      name: "design.filoq-labels.json",
      mimeType: "application/json",
      buffer: Buffer.from(file),
    });
    await expect(dialog.getByRole("alert")).toHaveCount(0);
    await expect(
      dialog.getByRole("checkbox", { name: new RegExp(`^${designName} · `) }),
    ).toBeChecked();
    await dialog.getByRole("button", { name: "Import 1 design" }).click();
    await expect(dialog).toBeHidden();

    // The copy is opened, and the original is still there under its own name.
    await expect(page.getByPlaceholder("Design name")).toHaveValue(
      importedName,
    );
    await expect(select.locator(`option:text-is("${designName}")`)).toHaveCount(
      1,
    );
    await expect(
      select.locator(`option:text-is("${importedName}")`),
    ).toHaveCount(1);
  });

  await test.step("both survive a reload", async () => {
    await page.reload();
    await expect(select.locator(`option:text-is("${designName}")`)).toHaveCount(
      1,
    );
    await expect(
      select.locator(`option:text-is("${importedName}")`),
    ).toHaveCount(1);
  });
});
