# Visual testing with Visual Regression Tracker

The `screenshots` project (`tests/screenshots.spec.ts`) shoots the main pages in light and dark, at
desktop (1280×800) and phone (390×844) size: 48 images per run. CI sends them to a self-hosted
[Visual Regression Tracker](https://github.com/Visual-Regression-Tracker/Visual-Regression-Tracker)
(VRT), which compares each one with the approved image of the same name and viewport.

- A branch is compared with its own approved images, or with master's while it has none.
- Up to 0.01 % differing pixels still count as a match (`DIFF_TOLERANCE_PERCENT` in `tests/visual.ts`):
  enough for antialiasing noise between runs, too little for a changed badge or label.
- Changed or new images wait in VRT's web UI for approval. CI sets the commit status
  `visual-regression` to failure and links the first of them; the job summary lists them all.
- After approving, re-run the `test-frontend-v2` job to turn the status green.
- Every run also keeps the images as the `client_v2-screenshots` artifact, with or without VRT.

## Turning it on

1. Run VRT (Docker Compose: `ui`, `api`, `migration`, `postgres`). Its **API** must be reachable from
   GitHub's runners over HTTPS. The web UI only needs to be reachable by whoever reviews.
2. In VRT, create the project `FiloQ Spoolman` with main branch `master`.
3. In the repository settings:
   - secret `VRT_APIURL`: the API's public URL, e.g. `https://vrt-api.example.com`
   - secret `VRT_APIKEY`: the API key of a VRT user with access to the project
   - variable `VRT_ENABLED`: `true`
   - variable `VRT_PROJECT`: only if the project is not called `FiloQ Spoolman`
4. Push to master and approve the 48 new images in VRT. They are the baseline from then on.

Pull requests from forks get no secrets: their screenshots are taken and kept as an artifact, but
not compared.

## Running locally

Without `VRT_UPLOAD` the images only land in `./screenshots/`. To compare against a VRT server, start
the instances from `docker-compose.yml` and set:

```sh
VRT_UPLOAD=1 VRT_APIURL=http://localhost:4200 VRT_APIKEY=… VRT_PROJECT="FiloQ Spoolman" \
VRT_BRANCHNAME=my-branch VRT_SOURCEBRANCH=master npx playwright test --project screenshots
```

The results are also written to `vrt-results.jsonl`, one line per image.
