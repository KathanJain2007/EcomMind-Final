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
2. Run both builds above from the merged code.
3. As the repository owner, publish the files as the latest release:

```bash
gh release create desktop-v1.0.0 dist/EcomMind-mac.dmg dist/EcomMind-windows.exe dist/latest-mac.yml dist/latest.yml --title "EcomMind desktop 1.0.0"
```

The website's `/download` page shows it within about ten minutes. The page and the app's update check both read the repository's latest release, so don't publish other kinds of release here. Only the owner can create, move or delete tags, and a published release's files can't be changed.

## Signing

Without certificates both systems warn people the first time they open the app, and the Mac app can't update itself; it points to `/download` instead. For Mac, join the Apple Developer Program and set `CSC_LINK` (the .p12 certificate), `CSC_KEY_PASSWORD`, `APPLE_ID`, `APPLE_APP_SPECIFIC_PASSWORD` and `APPLE_TEAM_ID` when building. The app is then signed, notarized and self-updating. Windows needs its own certificate, or the Microsoft Store.
