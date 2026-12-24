import { app, dialog, shell } from 'electron'
import updater from 'electron-updater'

const SIX_HOURS = 6 * 60 * 60 * 1000

/**
 * New versions of the app itself. The website inside is always current, so these are rare.
 * Windows downloads the update and installs it on restart. A Mac only accepts that from a signed
 * app, so until the app is signed ("macSelfUpdate" in package.json) it points to the Download page.
 */
export function createUpdater({ canInstall, downloadPage }) {
  const { autoUpdater } = updater
  autoUpdater.autoDownload = canInstall
  autoUpdater.logger = null
  let offered = null // ask about each version once per launch
  let asked = false // someone chose "Check for Updates…" and is waiting for an answer

  const ask = async (version, message, detail, accept, onAccept) => {
    if (offered === version && !asked) return
    offered = version
    asked = false
    const { response } = await dialog.showMessageBox({ type: 'info', message, detail, buttons: [accept, 'Later'], defaultId: 0, cancelId: 1 })
    if (response === 0) onAccept()
  }

  autoUpdater.on('update-available', ({ version }) => {
    if (!canInstall) void ask(version, `EcomMind ${version} is available`, 'Download it and replace the app in Applications.', 'Download', () => shell.openExternal(downloadPage))
  })
  autoUpdater.on('update-downloaded', ({ version }) => {
    void ask(version, `EcomMind ${version} is ready`, 'Restart to finish updating.', 'Restart now', () => autoUpdater.quitAndInstall())
  })

  const check = async (byHand = false) => {
    if (!app.isPackaged) return
    asked = byHand
    try {
      const result = await autoUpdater.checkForUpdates()
      if (byHand && !result?.isUpdateAvailable) {
        asked = false
        await dialog.showMessageBox({ type: 'info', message: 'You have the latest version', detail: `EcomMind ${app.getVersion()}` })
      }
    } catch {
      if (byHand) {
        asked = false
        await dialog.showMessageBox({ type: 'warning', message: 'Couldn’t check for updates', detail: 'Check your connection and try again.' })
      }
    }
  }
  return { check, start: () => { void check(); setInterval(check, SIX_HOURS) } }
}
