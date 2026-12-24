import { Menu, shell } from 'electron'

export function installMenu({ mac, site, go, back, forward, checkForUpdates }) {
  const updates = { label: 'Check for Updates…', click: checkForUpdates }
  const page = (label, path, accelerator) => ({ label, accelerator, click: () => go(path) })
  Menu.setApplicationMenu(Menu.buildFromTemplate([
    ...(mac ? [{
      role: 'appMenu',
      submenu: [{ role: 'about' }, updates, { type: 'separator' }, page('Settings…', '/settings', 'Cmd+,'), { type: 'separator' },
        { role: 'hide' }, { role: 'hideOthers' }, { role: 'unhide' }, { type: 'separator' }, { role: 'quit' }],
    }] : [{ label: 'File', submenu: [page('Settings', '/settings', 'Ctrl+,'), { type: 'separator' }, { role: 'quit' }] }]),
    { role: 'editMenu' },
    { label: 'View', submenu: [{ role: 'reload' }, { type: 'separator' }, { role: 'resetZoom' }, { role: 'zoomIn' }, { role: 'zoomOut' }, { type: 'separator' }, { role: 'togglefullscreen' }] },
    {
      label: 'Go',
      submenu: [
        { label: 'Back', accelerator: mac ? 'Cmd+[' : 'Alt+Left', click: back }, { label: 'Forward', accelerator: mac ? 'Cmd+]' : 'Alt+Right', click: forward }, { type: 'separator' },
        page('Overview', '/overview', 'CmdOrCtrl+1'), page('Inventory', '/inventory', 'CmdOrCtrl+2'), page('Sales Analytics', '/analytics', 'CmdOrCtrl+3'),
        page('Agent Activity', '/activity', 'CmdOrCtrl+4'), page('Profit & Loss', '/profit', 'CmdOrCtrl+5'),
      ],
    },
    { role: 'windowMenu' },
    { role: 'help', submenu: [{ label: 'EcomMind Website', click: () => shell.openExternal(site) }, { label: 'Contact', click: () => shell.openExternal(`${site}/contact`) }, ...(mac ? [] : [updates])] },
  ]))
}
