// EcomMind for Mac and Windows: the EcomMind website in its own window, with the browser doing Google sign-in.
import { app, BrowserWindow, ipcMain, nativeTheme, screen, session, shell } from 'electron'
import { readFileSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { destination, parseSignInLink, signInUrl } from './links.js'
import { installMenu } from './menu.js'
import { createUpdater } from './updates.js'

const here = dirname(fileURLToPath(import.meta.url))
const { siteUrl, macSelfUpdate } = JSON.parse(readFileSync(join(here, '..', 'package.json'), 'utf8'))
const SITE = new URL(siteUrl).origin
const MAC = process.platform === 'darwin'
let win = null

const WEB_PREFERENCES = {
  preload: join(here, 'preload.cjs'),
  additionalArguments: [`--ecommind-origin=${SITE}`, `--ecommind-version=${app.getVersion()}`],
  contextIsolation: true,
  sandbox: true,
  nodeIntegration: false,
}

// ---------------------------------------------------------------- window
const stateFile = () => join(app.getPath('userData'), 'window.json')

function savedBounds() {
  try {
    const { bounds, maximized } = JSON.parse(readFileSync(stateFile(), 'utf8'))
    // Forget a position on a screen that is no longer connected.
    const { workArea: a } = screen.getDisplayMatching(bounds)
    const visible = bounds.x < a.x + a.width - 100 && bounds.x + bounds.width > a.x + 100 && bounds.y >= a.y - 10 && bounds.y < a.y + a.height - 100
    return { bounds: visible ? bounds : { width: bounds.width, height: bounds.height }, maximized }
  } catch {
    return { bounds: { width: 1360, height: 860 }, maximized: false }
  }
}

function createWindow() {
  const { bounds, maximized } = savedBounds()
  win = new BrowserWindow({
    ...bounds, minWidth: 420, minHeight: 560, title: 'EcomMind', show: false,
    backgroundColor: nativeTheme.shouldUseDarkColors ? '#0c1020' : '#f4f6fb',
    webPreferences: WEB_PREFERENCES,
  })
  if (maximized) win.maximize()
  win.once('ready-to-show', () => win?.show())
  win.on('close', () => {
    try { writeFileSync(stateFile(), JSON.stringify({ bounds: win.getNormalBounds(), maximized: win.isMaximized() })) } catch { /* the next launch uses the default size */ }
  })
  win.on('closed', () => { win = null })
  win.webContents.on('did-fail-load', (_e, code, _text, url, isMainFrame) => {
    const ABORTED = -3 // a newer navigation replaced this one
    if (isMainFrame && code !== ABORTED && url.startsWith(SITE)) void win?.loadFile(join(here, 'offline.html'), { query: { retry: url } })
  })
  void win.loadURL(`${SITE}/overview`) // the site itself sends people who aren't signed in to its sign-in form
}

function showWindow() {
  if (!win) return createWindow()
  if (win.isMinimized()) win.restore()
  win.show()
  win.focus()
}

// ---------------------------------------------------------------- what pages may do
app.on('web-contents-created', (_e, contents) => {
  const stayOnSite = (event) => {
    const where = destination(event.url, SITE)
    if (where === 'app') return
    event.preventDefault()
    if (where === 'browser') void shell.openExternal(event.url)
  }
  contents.on('will-navigate', stayOnSite)
  contents.on('will-redirect', (event) => { if (event.isMainFrame) stayOnSite(event) })
  contents.on('will-attach-webview', (event) => event.preventDefault())
  contents.setWindowOpenHandler(({ url }) => {
    // Printable reports open an empty window and write into it; dispute files open from the site.
    if (url === 'about:blank' || destination(url, SITE) === 'app') {
      return { action: 'allow', overrideBrowserWindowOptions: { width: 960, height: 800, webPreferences: WEB_PREFERENCES } }
    }
    if (destination(url, SITE) === 'browser') void shell.openExternal(url)
    return { action: 'deny' }
  })
})

// ---------------------------------------------------------------- Google sign-in through the browser
ipcMain.handle('sign-in-with-browser', async (event, challenge, confirm) => {
  if (event.senderFrame !== win?.webContents.mainFrame || event.senderFrame.origin !== SITE) throw new Error('Not allowed')
  await shell.openExternal(signInUrl(SITE, challenge, confirm))
})

function openLink(url) {
  const result = parseSignInLink(url)
  showWindow()
  if (result && win.webContents.getURL().startsWith(`${SITE}/`)) win.webContents.send('sign-in-code', result)
}

// ---------------------------------------------------------------- start
function start() {
  const allowed = new Set(['clipboard-sanitized-write', 'fullscreen'])
  session.defaultSession.setPermissionRequestHandler((_wc, permission, callback) => callback(allowed.has(permission)))
  session.defaultSession.setPermissionCheckHandler((_wc, permission) => allowed.has(permission))
  const updates = createUpdater({ canInstall: MAC ? macSelfUpdate : true, downloadPage: `${SITE}/download` })
  const history = () => win?.webContents.navigationHistory
  installMenu({
    mac: MAC, site: SITE,
    go: (path) => { showWindow(); void win.loadURL(SITE + path) },
    back: () => { if (history()?.canGoBack()) history().goBack() },
    forward: () => { if (history()?.canGoForward()) history().goForward() },
    checkForUpdates: () => updates.check(true),
  })
  createWindow()
  updates.start()
}

if (!app.requestSingleInstanceLock()) {
  app.quit()
} else {
  if (app.isPackaged) app.setAsDefaultProtocolClient('ecommind')
  app.setAppUserModelId('com.ecommind.desktop')
  // Windows starts a second copy with the link; a Mac tells the running app.
  app.on('second-instance', (_e, argv) => {
    const link = argv.find((a) => a.startsWith('ecommind://'))
    if (link) openLink(link)
    else showWindow()
  })
  app.on('open-url', (event, url) => {
    event.preventDefault()
    if (app.isReady()) openLink(url)
  })
  app.on('window-all-closed', () => { if (!MAC) app.quit() })
  app.on('activate', () => { if (app.isReady()) showWindow() })

  // Not a top-level await: Electron only becomes ready once this file has finished loading.
  void app.whenReady().then(start)
}
