// Without an Apple certificate the Mac app is signed "ad hoc": it runs, but people must allow it once
// in System Settings and it can't update itself. Set CSC_LINK and the Apple API key variables to sign it properly.
const signedMac = !!process.env.CSC_LINK

module.exports = {
  appId: 'com.ecommind.desktop',
  productName: 'EcomMind',
  copyright: 'EcomMind',
  directories: { output: 'dist' },
  files: ['src/**/*', '!src/**/*.test.js', 'package.json'],
  extraMetadata: { macSelfUpdate: signedMac },
  protocols: [{ name: 'EcomMind', schemes: ['ecommind'] }],
  publish: { provider: 'generic', url: 'https://github.com/KathanJain2007/EcomMind-Final/releases/latest/download' },
  electronFuses: {
    runAsNode: false,
    enableNodeOptionsEnvironmentVariable: false,
    enableNodeCliInspectArguments: false,
    enableEmbeddedAsarIntegrityValidation: true,
    onlyLoadAppFromAsar: true,
  },
  mac: {
    category: 'public.app-category.business',
    icon: 'build/icon-mac.png',
    target: [{ target: 'dmg', arch: 'universal' }, ...(signedMac ? [{ target: 'zip', arch: 'universal' }] : [])],
    artifactName: 'EcomMind-mac.${ext}',
    minimumSystemVersion: '12.0',
    ...(signedMac ? { hardenedRuntime: true, notarize: true } : { identity: '-', hardenedRuntime: false, notarize: false }),
  },
  // Not just "EcomMind": people mistook the opened installer disk for the app itself.
  dmg: { title: 'Install EcomMind' },
  win: { icon: 'build/icon-win.png', target: [{ target: 'nsis', arch: 'x64' }], artifactName: 'EcomMind-windows.${ext}' },
  nsis: { oneClick: true, perMachine: false },
}
