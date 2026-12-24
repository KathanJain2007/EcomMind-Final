// The only thing the website can reach in the app: open the browser to sign in, and hear the code come back.
const { contextBridge, ipcRenderer } = require('electron')

const arg = (name) => process.argv.find((a) => a.startsWith(`--${name}=`))?.slice(name.length + 3)

if (location.origin === arg('ecommind-origin')) {
  contextBridge.exposeInMainWorld('ecommindDesktop', {
    platform: process.platform,
    version: arg('ecommind-version'),
    signInWithBrowser: (challenge, confirm) => ipcRenderer.invoke('sign-in-with-browser', challenge, confirm),
    onSignInCode: (listener) => {
      const handler = (_event, result) => listener(result)
      ipcRenderer.on('sign-in-code', handler)
      return () => ipcRenderer.removeListener('sign-in-code', handler)
    },
  })
}
