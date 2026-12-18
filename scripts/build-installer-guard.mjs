// makensis is a 32-bit process even for the Windows x64 payload. A native plug-in
// keeps file handles and the private HKCU mapping in that same process.
import { execFileSync } from 'node:child_process';
import { existsSync, mkdtempSync, readFileSync, readdirSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = resolve(dirname(fileURLToPath(import.meta.url)), '../apps/framework/desktop/src-tauri');
function latest(root, required) {
  const version = readdirSync(root).filter(v => /^[\d.]+$/.test(v) && existsSync(join(root,v,required)))
    .sort((a, b) => b.localeCompare(a, 'en', { numeric: true }))[0];
  if (!version) throw new Error('Missing x86 MSVC build tools or Windows SDK in ' + root);
  return version;
}

export function buildGuard(template, manifest) {
  const pf = process.env['ProgramFiles(x86)'];
  const locator = join(pf, 'Microsoft Visual Studio/Installer/vswhere.exe');
  const installation = execFileSync(locator, ['-latest', '-products', '*', '-requires',
    'Microsoft.VisualStudio.Component.VC.Tools.x86.x64', '-property', 'installationPath', '-utf8'],
    { encoding: 'utf8', windowsHide: true }).trim();
  if (!installation) throw new Error('Install MSVC x86/x64 build tools for the NSIS file guard');
  const tools = join(installation, 'VC/Tools/MSVC');
  const vc = join(tools, latest(tools, 'bin/Hostx64/x86/cl.exe'));
  const sdk = process.env.WindowsSdkDir || join(pf, 'Windows Kits/10');
  const version = latest(join(sdk, 'Include'), 'um/Windows.h');
  const dir = mkdtempSync(resolve(dirname(template), 'guard-'));
  const privateTest = manifest.isolated && readFileSync(template, 'utf8').includes('advapi32::RegOverridePredefKey');
  // inventory() only accepts simple, bounded relative names. No registry or
  // runtime strings are interpreted as a path list by the native guard.
  writeFileSync(join(dir, 'guard-plan.h'), [
    `static constexpr wchar_t isolatedRoot[] = L${JSON.stringify(manifest.isolated ? dirname(dirname(resolve(template))) : '')};`,
    `static constexpr wchar_t product[] = L"${manifest.product}";`,
    `static constexpr wchar_t packageVersion[] = L"${manifest.version}";`,
    `static constexpr wchar_t manifestHash[] = L"${manifest.manifestSha256}";`,
    'static constexpr Input plan[] = {',
    ...manifest.files.map(({path, kind, sha256}) => `  {L"${path}", L"${kind}", L"${sha256}"},`),
    '  {L"uninstall.exe", L"uninstaller", L""},', '};', '',
  ].join('\n'));
  const args = ['/nologo','/std:c++17','/utf-8','/EHsc','/MT','/O2','/W4','/LD','/permissive-',
    '/DUNICODE','/D_UNICODE','/DNOMINMAX','/D_WIN32_WINNT=0x0A00',
    ...(privateTest ? ['/DMOKU_PRIVATE_TEST'] : []), '/I' + dir, '/I' + join(vc, 'include'),
    ...['shared','um','ucrt'].map(part => '/I' + join(sdk,'Include',version,part)),
    join(here, 'installer-guard.cpp'), '/link','/OUT:MokuGuard.dll', '/DYNAMICBASE','/NXCOMPAT',
    '/LIBPATH:' + join(vc,'lib/x86'), ...['ucrt','um'].map(part => '/LIBPATH:' + join(sdk,'Lib',version,part,'x86')),
    'kernel32.lib', 'advapi32.lib', 'crypt32.lib', 'bcrypt.lib','ole32.lib'];
  try {
    execFileSync(join(vc,'bin/Hostx64/x86/cl.exe'), args, { cwd: dir, windowsHide: true, encoding: 'utf8' });
  } catch (error) {
    throw new Error('NSIS file guard compilation failed: ' + (error.stdout || error.message));
  }
  return dir;
}
