# EcomMind desktop app

The EcomMind website in its own window for Mac and Windows (Electron). Pages, accounts and data all come from the live site, so website changes appear in the app as soon as they are merged. It needs an internet connection and shows a "Can't reach EcomMind" screen without one.

## How Google sign-in works

Google refuses to run inside app windows, so the app opens the normal browser at `/desktop-login`. After Google confirms who it is, the site gives the browser a one-time code and opens `ecommind://signin`. The app swaps the code for its own session. A code works once, for five minutes, and only in the app that asked for it (`backend/app/services/app_codes.py`).

## Run and build

```bash
cd desktop
npm install
npm start            # opens the live site; ecommind:// links only work in a built app
npm run build:mac    # dist/EcomMind-mac.dmg (Apple silicon and Intel)
npm run build:win    # dist/EcomMind-windows.exe
```

To build against a local site, add `-- -c.extraMetadata.siteUrl=http://localhost:3000`.

## Publish a version

1. Raise `version` in `desktop/package.json` and merge it. Website-only changes don't need a new version.
2. Push a matching tag, such as `desktop-v1.0.0`. GitHub Actions builds both installers into a **draft** release.
3. Try the installers, then publish the draft as the latest release. The website's `/download` page picks it up within about ten minutes.

`/download` and the app's update check both read the repository's latest release, so don't publish other kinds of release here.

Only the repository owner can create, move or delete tags, and a published release's files can't be changed (GitHub's immutable releases). A **draft** can still be edited by anyone with write access, so publish it soon after the build finishes and check that the files' SHA-256 values match the ones printed at the end of the build.

## Signing

Without certificates both systems warn people the first time they open the app, and the Mac app can't update itself; it points to `/download` instead. For Mac, join the Apple Developer Program and add these repository secrets: `MAC_CERTIFICATE` (base64 .p12), `MAC_CERTIFICATE_PASSWORD`, `APPLE_ID`, `APPLE_APP_SPECIFIC_PASSWORD`, `APPLE_TEAM_ID`. The next build is then signed, notarized and self-updating. Windows needs its own certificate, or the Microsoft Store.
