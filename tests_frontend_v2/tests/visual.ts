import { appendFile, mkdir, writeFile } from "node:fs/promises";
import { VisualRegressionTracker } from "@visual-regression-tracker/sdk-js";
import type { Page } from "@playwright/test";
import { expect } from "@playwright/test";

/**
 * Visual snapshots for the self-hosted Visual Regression Tracker (VRT,
 * github.com/Visual-Regression-Tracker). VRT compares each image with the
 * approved one of the same name, viewport and branch; changes wait in its web UI
 * for approval.
 *
 * Every shot is also written to ./screenshots/, so a run without VRT (local, or a
 * fork's pull request, which gets no secrets) still leaves the images to look at.
 *
 * VRT is used only when VRT_UPLOAD is set; it then needs VRT_APIURL, VRT_APIKEY,
 * VRT_PROJECT and VRT_BRANCHNAME, plus optionally VRT_SOURCEBRANCH and
 * VRT_CIBUILDID (see .github/workflows/ci.yml). Each result is appended to
 * vrt-results.jsonl for the CI step that reports them on the commit.
 */

export const SCREENSHOT_DIR = "screenshots";
export const RESULTS_FILE = "vrt-results.jsonl";

// Share of differing pixels, in percent, that still counts as a match. Two CI runs
// of an unchanged page differ in up to ~30 antialiased pixels (0.003 % of a
// desktop shot); the smallest real change seen, the bell's unread count, is ~200
// (0.02 %). 0.01 % sits between: ~100 pixels on desktop, ~33 on a phone.
const DIFF_TOLERANCE_PERCENT = 0.01;

export interface Viewport {
  width: number;
  height: number;
}

let vrt: VisualRegressionTracker | null = null;

function required(name: string): string {
  const value = process.env[name];
  if (!value) throw new Error(`VRT_UPLOAD is set but ${name} is not`);
  return value;
}

/** Open the VRT build for this run. A no-op unless VRT_UPLOAD is set. */
export async function startVisual(): Promise<void> {
  await mkdir(SCREENSHOT_DIR, { recursive: true });
  if (!process.env.VRT_UPLOAD) return;
  vrt = new VisualRegressionTracker({
    apiUrl: required("VRT_APIURL"),
    apiKey: required("VRT_APIKEY"),
    project: required("VRT_PROJECT"),
    branchName: required("VRT_BRANCHNAME"),
    sourceBranch: process.env.VRT_SOURCEBRANCH || undefined,
    // A retried test restarts the worker and with it this module: the same
    // ciBuildId makes the second start join the build of the first.
    ciBuildId: process.env.VRT_CIBUILDID || undefined,
    // Differences are reported on the commit by CI, not as a failed test: a
    // changed screen is not a broken one, and the functional tests still run.
    enableSoftAssert: true,
  });
  await vrt.start();
}

/** Close the VRT build, so the web UI shows it as finished. */
export async function stopVisual(): Promise<void> {
  await vrt?.stop();
  vrt = null;
}

/**
 * Wait for what a screenshot taken too early would catch half-done: web fonts,
 * images, and anything marked aria-busy.
 */
async function settle(page: Page): Promise<void> {
  // Switching the colour scheme starts colour transitions; caught half-way they
  // show up as a diff of every link and border. Playwright's `animations:
  // "disabled"` only settles what runs at the moment of the shot, so switch
  // transitions and animations off outright. Adding the tag again is harmless.
  await page.addStyleTag({
    content: "*, *::before, *::after { transition: none !important; animation: none !important; }",
  });
  await page.evaluate(() => document.fonts.ready);
  await expect(page.locator('[aria-busy="true"]')).toHaveCount(0);
  await page.waitForFunction(() => Array.from(document.images).every((img) => img.complete));
}

/** Shoot the page at each viewport, save it, and hand it to VRT when that is on. */
export async function shoot(page: Page, name: string, viewports: Viewport[]): Promise<void> {
  const original = page.viewportSize();
  for (const viewport of viewports) {
    await page.setViewportSize(viewport);
    await settle(page);
    const image = await page.screenshot({ fullPage: true, animations: "disabled", caret: "hide" });
    const size = `${viewport.width}x${viewport.height}`;
    await writeFile(`${SCREENSHOT_DIR}/${name} ${size}.png`, image);
    if (!vrt) continue;
    const result = await vrt.track(
      {
        name,
        imageBuffer: image,
        browser: "chromium",
        os: "linux",
        viewport: size,
        diffTollerancePercent: DIFF_TOLERANCE_PERCENT,
      },
      // Resubmitting the very same image cannot change the outcome.
      0,
    );
    const { status, url, diffPercent } = result.testRunResponse;
    await appendFile(RESULTS_FILE, JSON.stringify({ name, viewport: size, status, url, diffPercent }) + "\n");
  }
  if (original) await page.setViewportSize(original);
}
