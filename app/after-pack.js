// electron-builder hook: stamps the Workov icon and version info on the exe, so the taskbar, Start menu and Apps list
// show it instead of the default Electron atom. (electron-builder's own editing needs a download that fails on some
// Windows setups, so the rcedit package does it here.)
'use strict';
const path = require('node:path');
exports.default = async function afterPack(ctx) {
  for (const f of ['icon.png', 'icon.ico']) if (!require('node:fs').existsSync(path.join(__dirname, f))) throw new Error(f + ' is missing: run "npm run icon" first, or the tray shows no logo.');
  if (ctx.electronPlatformName !== 'win32') return; // only a Windows exe is stamped
  const rcedit = require('rcedit');
  const exe = path.join(ctx.appOutDir, ctx.packager.appInfo.productFilename + '.exe');
  await (rcedit.rcedit || rcedit)(exe, {
    icon: path.join(__dirname, 'icon.ico'),
    'version-string': { ProductName: 'Workov', FileDescription: 'Workov', CompanyName: 'Workov', OriginalFilename: 'Workov.exe' },
  });
};
