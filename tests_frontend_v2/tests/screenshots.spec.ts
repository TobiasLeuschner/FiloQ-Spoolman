import { request as playwrightRequest } from "@playwright/test";
import type { APIRequestContext, Page, Request } from "@playwright/test";
import { test, expect } from "./fixtures";
import { expectAppShell, TEST_PASSWORD, TEST_USERNAME } from "./helpers";
import { shoot, startVisual, stopVisual } from "./visual";

/**
 * Visual snapshots of the main pages, compared by the self-hosted Visual
 * Regression Tracker with the approved ones of master (see ./visual.ts). CI
 * reports the changed ones on the commit as the "visual-regression" status.
 *
 * Runs as its own Playwright project, before the functional specs, against an
 * empty database: it seeds a fixed dataset so ids, names and numbers come out
 * the same every run. Any drift between runs shows up as a false diff, so keep
 * the seed free of anything time- or order-dependent.
 *
 * Without VRT_UPLOAD nothing is uploaded; the images land in ./screenshots/
 * for a local look either way.
 *
 * Taken the way FiloQ Spoolman ships: with sign-in on. The instance starts
 * unclaimed, so the first shot is the setup screen; the owner account is then
 * created with the default test login, and every later page is shot signed in
 * as that account.
 */

const VIEWPORTS = [
  { width: 1280, height: 800 },
  { width: 390, height: 844 },
];

// Fixed timestamps so "last used" style fields never depend on when CI ran.
const USED_AT = "2025-01-15T12:00:00Z";

// One API context for the whole run: it carries the owner's session cookie, which
// the pages borrow (see signIn) instead of going through the login form each time.
let api: APIRequestContext;

async function csrfHeader(): Promise<Record<string, string>> {
  const { cookies } = await api.storageState();
  const csrf = cookies.find((c) => c.name === "spoolman_csrf")?.value;
  return csrf ? { "X-CSRF-Token": csrf } : {};
}

async function signIn(page: Page): Promise<void> {
  const { cookies } = await api.storageState();
  await page.context().addCookies(cookies);
}

async function post<T = { id: number }>(
  request: APIRequestContext,
  path: string,
  data: object,
): Promise<T> {
  const res = await request.post(`/api/v1/${path}`, {
    data,
    headers: await csrfHeader(),
  });
  expect(res.ok(), `POST ${path}: ${await res.text()}`).toBeTruthy();
  return res.json();
}

async function seed(request: APIRequestContext): Promise<void> {
  const prusa = await post(request, "vendor", {
    name: "Prusament",
    empty_spool_weight: 193,
  });
  const polymaker = await post(request, "vendor", {
    name: "Polymaker",
    empty_spool_weight: 140,
  });

  const filaments = [
    {
      vendor_id: prusa.id,
      name: "Galaxy Black",
      material: "PLA",
      color_hex: "1A1A1A",
      density: 1.24,
    },
    {
      vendor_id: prusa.id,
      name: "Jet Orange",
      material: "PETG",
      color_hex: "F26722",
      density: 1.27,
    },
    {
      vendor_id: polymaker.id,
      name: "PolyTerra Sakura Pink",
      material: "PLA",
      color_hex: "F4A7B9",
      density: 1.24,
    },
    {
      vendor_id: polymaker.id,
      name: "PolyLite Teal",
      material: "ABS",
      color_hex: "008080",
      density: 1.04,
    },
    {
      vendor_id: polymaker.id,
      name: "Dual Silk Sunrise",
      material: "PLA",
      multi_color_hexes: "FFD700,C0392B",
      multi_color_direction: "coaxial",
      density: 1.24,
    },
  ];

  const ids: number[] = [];
  for (const f of filaments) {
    ids.push(
      (await post(request, "filament", { diameter: 1.75, weight: 1000, ...f }))
        .id,
    );
  }

  const spools = [
    { filament_id: ids[0], used_weight: 0, location: "Shelf A" },
    {
      filament_id: ids[0],
      used_weight: 640,
      lot_nr: "LOT-2026-0915-A7",
      location: "Printer 1",
      first_used: USED_AT,
      last_used: USED_AT,
    },
    {
      filament_id: ids[1],
      used_weight: 120,
      location: "Shelf A",
      first_used: USED_AT,
      last_used: USED_AT,
    },
    {
      filament_id: ids[2],
      used_weight: 910,
      location: "Dry box",
      first_used: USED_AT,
      last_used: USED_AT,
    },
    { filament_id: ids[3], used_weight: 0, location: "Shelf B" },
    {
      filament_id: ids[4],
      used_weight: 300,
      location: "Printer 2",
      first_used: USED_AT,
      last_used: USED_AT,
    },
  ];
  for (const s of spools) await post(request, "spool", s);
}

async function snap(page: Page, name: string): Promise<void> {
  // "Registered" is the server-side creation time, which the API can't set, so
  // it would change every day. Blank out its value (Field renders the label as a
  // `.k` cell with the value as its next sibling).
  await page.evaluate(() => {
    document.querySelectorAll(".k").forEach((k) => {
      if (k.textContent?.trim() === "Registered") {
        (k.nextElementSibling as HTMLElement | null)?.style.setProperty(
          "visibility",
          "hidden",
        );
      }
    });
    // The footer shows the app version, which changes with every release and
    // would flag every page. Pin it to a fixed text of the same shape.
    const footer = document.querySelector("footer .version");
    if (footer) {
      const walker = document.createTreeWalker(footer, NodeFilter.SHOW_TEXT);
      for (let n = walker.nextNode(); n; n = walker.nextNode()) {
        n.textContent = n.textContent!.replace(/v\d+\.\d+\.\d+\S*/, "v0.0.0");
      }
    }
  });
  for (const colorScheme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme });
    await shoot(page, `${name} (${colorScheme})`, VIEWPORTS);
  }
}

test.describe.configure({ mode: "serial" });

test.beforeAll(async () => {
  api = await playwrightRequest.newContext({
    baseURL: test.info().project.use.baseURL,
  });
  await startVisual();
});

test.afterAll(async () => {
  await api.dispose();
  await stopVisual();
});

test("screenshot: setup", async ({ page }) => {
  await page.goto("/");
  await expect(
    page.getByText("Claim this FiloQ Spoolman instance"),
  ).toBeVisible();
  await snap(page, "setup");

  // Claim the instance with the default test login, then seed as its owner.
  const res = await api.post("/api/v1/auth/setup", {
    data: { username: TEST_USERNAME, password: TEST_PASSWORD },
  });
  expect(res.status(), await res.text()).toBe(201);
  await seed(api);

  // The seed leaves spools running low, and the server turns that into
  // notifications on its next tick, up to 20 s later. Wait for them, or the bell
  // in the top bar shows a count on some pages of one run and not of the next.
  // Wait for the exact number: a tick that falls mid-seed sees only some spools
  // and leaves the rest to the next one. Two: spool #3 is due for drying and #4
  // is nearly empty. Update it when the seed changes. (The update check, which
  // would add a third, is off for this instance; see docker-compose.yml.)
  await expect
    .poll(
      async () => {
        const summary = await api.get("/api/v1/notification/summary");
        return ((await summary.json()) as { unread: number }).unread;
      },
      {
        message: "notifications for the seeded spools",
        intervals: [1_000],
        timeout: 45_000,
      },
    )
    .toBe(2);
});

test("screenshot: sign-in", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByText("Sign in to FiloQ Spoolman")).toBeVisible();
  await snap(page, "sign-in");
});

const PAGES = [
  { path: "/", name: "library" },
  { path: "/?lots=1", name: "library with lot numbers" },
  { path: "/dashboard", name: "dashboard" },
  { path: "/labels", name: "labels" },
  { path: "/settings", name: "settings" },
  { path: "/filament/show/1", name: "filament detail" },
  { path: "/spool/show/2", name: "spool detail" },
  { path: "/account", name: "account" },
  { path: "/migrate", name: "migrate" },
];

// The app shell (logo) paints before any data arrives, and shoot() only waits for
// aria-busy, fonts and images, so shoot only once the API has been quiet for a
// moment. Otherwise the first shot of a page catches it mid-load (an empty
// Library list) and the Registered blanking in snap() misses fields not yet rendered.
async function gotoSettled(page: Page, path: string): Promise<void> {
  let inflight = 0;
  let quietSince = 0;
  const isApi = (r: Request) => r.url().includes("/api/v1/");
  const finished = (r: Request) => {
    if (!isApi(r)) return;
    inflight--;
    quietSince = Date.now();
  };
  page.on("request", (r) => {
    if (isApi(r)) inflight++;
  });
  page.on("requestfinished", finished);
  page.on("requestfailed", finished);
  await page.goto(path);
  await expectAppShell(page);
  quietSince = Math.max(quietSince, Date.now());
  await expect
    .poll(() => inflight === 0 && Date.now() - quietSince >= 300, {
      intervals: [50],
      timeout: 15_000,
    })
    .toBe(true);
}

for (const { path, name } of PAGES) {
  test(`screenshot: ${name}`, async ({ page }) => {
    await signIn(page);
    await gotoSettled(page, path);
    await snap(page, name);
  });
}

test("screenshot: filament print picker", async ({ page }) => {
  await signIn(page);
  // A fixed catalog shows the pager without changing the shared seed.
  await page.route("**/api/v1/filament?*", async (route) => {
    const url = new URL(route.request().url());
    const offset = Number(url.searchParams.get("offset") ?? 0);
    const limit = Number(url.searchParams.get("limit"));
    const filaments = Array.from({ length: 101 }, (_, i) => ({
      id: 101 - i,
      name: `Print filament ${101 - i}`,
      material: "PLA",
      diameter: 1.75,
      density: 1.24,
    }));
    await route.fulfill({
      json: filaments.slice(offset, offset + limit),
      headers: { "X-Total-Count": "101" },
    });
  });
  await gotoSettled(page, "/labels");
  await page.getByRole("button", { name: "New", exact: true }).click();
  await page
    .getByRole("dialog")
    .getByRole("button", { name: /^Default/ })
    .click();
  await page.getByRole("button", { name: "Filament", exact: true }).click();
  await page.getByRole("button", { name: "Print", exact: true }).click();
  const picker = page.locator(".print-panel .col.spools");
  await expect(picker.locator(".spool-item")).toHaveCount(100);
  await expect(picker.getByRole("button", { name: "Next page" })).toBeEnabled();
  await snap(page, "filament print picker");
  page.once("dialog", (dialog) => dialog.accept());
  await page.getByRole("button", { name: "Delete", exact: true }).click();
});

// Not a screenshot, but it needs what this project has and the functional one lacks:
// sign-in on, so the top bar carries its full set of controls (bell, account, sign-out).
// One control too wide for a phone makes the whole page scroll sideways, which a
// screenshot cut to the viewport does not show.
test("no page scrolls sideways, on a phone or a small laptop", async ({
  page,
}) => {
  await signIn(page);
  const paths = [
    ...PAGES.map((p) => p.path),
    "/statistics",
    "/notifications",
    "/data",
    "/backups",
  ];
  for (const width of [320, 390, 1100]) {
    await page.setViewportSize({ width, height: 800 });
    for (const path of paths) {
      await gotoSettled(page, path);
      const scrollWidth = await page.evaluate(
        () => document.documentElement.scrollWidth,
      );
      expect(scrollWidth, `${path} at ${width}px`).toBeLessThanOrEqual(width);
    }
  }
});
