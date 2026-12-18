import { test } from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { existsSync, mkdtempSync, writeFileSync, copyFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

const header = fileURLToPath(new URL('../../apps/framework/desktop/src-tauri/installer-registry.h', import.meta.url));
const locator = join(process.env['ProgramFiles(x86)'] || '', 'Microsoft Visual Studio/Installer/vswhere.exe');

test('undo only installation-owned registry changes in a private application hive and an INI fixture', t => {
  if (process.platform !== 'win32' || !existsSync(locator)) return t.skip('Windows MSVC test');
  const vs = spawnSync(locator, ['-latest', '-products', '*', '-requires',
    'Microsoft.VisualStudio.Component.VC.Tools.x86.x64', '-property', 'installationPath', '-utf8'],
    { encoding: 'utf8', windowsHide: true });
  assert.equal(vs.status, 0, vs.stderr);
  if (!vs.stdout.trim()) return t.skip('MSVC x86 build tools unavailable');
  const folder = mkdtempSync(join(tmpdir(), 'moku-registry-'));
  t.after(() => rmSync(folder, { recursive: true, force: true }));
  const options = { cwd: folder, encoding: 'utf8', windowsHide: true, timeout: 60000 };
  copyFileSync(header, join(folder, 'installer-registry.h'));
  writeFileSync(join(folder, 'test.cpp'), source);
  const vars = join(vs.stdout.trim(), 'VC/Auxiliary/Build/vcvars32.bat');
  const build = spawnSync('cmd.exe', ['/d', '/s', '/c', '""' + vars +
    '" >nul && cl /nologo /std:c++17 /EHsc /MT /utf-8 /DNOMINMAX /W4 test.cpp advapi32.lib"'],
    { ...options, windowsVerbatimArguments: true });
  assert.equal(build.status, 0, build.stdout + build.stderr);
  const run = spawnSync(join(folder, 'test.exe'), [join(folder, 'test.dat'), join(folder, 'test.ini')], options);
  assert.equal(run.status, 0, run.stdout + run.stderr);
});

// Replace the predefined root at compile time. No process-global registry remapping.
const source = String.raw`
#include <windows.h>
#include <cstdint>
#include <cstring>
#include <algorithm>
#include <map>
#include <set>
#include <string>
#include <vector>
#include <cassert>
using Str = std::wstring;
using std::to_wstring;
constexpr wchar_t product[] = L"MokuTest";
constexpr auto root = L"D:\\Test";
HKEY hive;
#undef HKEY_CURRENT_USER
#define HKEY_CURRENT_USER hive
void require(bool ok, int code = 84) { if (!ok) throw code; }
#include "installer-registry.h"
constexpr auto operation = L"{00C43B41-559F-4879-BE32-BA26FA02006B}";
constexpr auto other = L"{14C75DB7-6EDB-4A2F-AC64-058462461B87}";
// Simulate a fresh process by discarding any transient state at each write.
bool interruptNext(RegistryBackup saved) {
    try { saved.restore(operation, []{ throw 92; }); }
    catch (int code) { assert(code == 92); return true; }
    return false;
}
constexpr auto key = L"Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\MokuTest";
constexpr auto location = L"Software\\Publisher\\MokuTest";
template<class F> void conflict(F fn) {
    try { fn(); } catch (int code) { assert(code == 88); return; }
    assert(false);
}
void put(const wchar_t* path, const wchar_t* name, Str value, DWORD type = REG_SZ) {
    assert(!RegSetKeyValueW(hive, path, name, type, value.c_str(), (DWORD)(value.size()+1)*2));
}
int wmain(int argc, wchar_t** argv) {
    assert(argc == 3 && !RegLoadAppKeyW(argv[1], &hive, KEY_ALL_ACCESS, 0, 0));
    HKEY handle;
    assert(!RegCreateKeyW(hive,L"Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall",&handle));
    RegCloseKey(handle);
    RegistryBackup fresh;
    fresh.capture(L"", L"Publisher", root, false);
    fresh.expect(L"", root);
    put(location,L"",root);
    fresh.expect(L"DisplayName", product);
    put(key,L"DisplayName",product);
    fresh.verify();
    int writes = 0;
    while (interruptNext(fresh)) assert(++writes < 12);
    assert(writes >= 2);
    fresh.restore(operation);
    assert(RegOpenKeyW(hive,key,&handle) == ERROR_FILE_NOT_FOUND);
    assert(RegOpenKeyW(hive,location,&handle) == ERROR_FILE_NOT_FOUND);
    assert(RegOpenKeyW(hive,L"Software\\Publisher",&handle) == ERROR_FILE_NOT_FOUND);

    RegistryBackup noWrites;
    noWrites.capture(L"", L"Publisher", root, false);
    assert(!RegCreateKeyW(hive,key,&handle));
    RegCloseKey(handle);
    conflict([&]{ noWrites.restore(); });
    noWrites.expect(L"DisplayName", product);
    conflict([&]{ noWrites.restore(operation); });
    assert(!RegDeleteKeyW(hive,key));

    put(location,L"",L"%TEMP%",REG_EXPAND_SZ);
    put(location,L"Unrelated",L"keep");
    put(key,L"MokuReceipt",L"prior");
    DWORD flag = 42;
    assert(!RegSetKeyValueW(hive,key,L"EstimatedSize",REG_DWORD,&flag,sizeof(flag)));
    RegistryBackup upgrade;
    upgrade.capture(L"", L"Publisher", root, false);
    upgrade.expect(L"", root);
    put(location,L"",root);
    upgrade.expect(L"MokuReceipt",L"pending");
    put(key,L"MokuReceipt",L"pending");
    upgrade.expect(L"MokuReceipt",L"new");
    // The second write failed; the previous transaction-owned value may still be present.
    upgrade.restore();
    wchar_t data[80]; DWORD size = sizeof(data), type = 0;
    assert(!RegGetValueW(hive, location,L"",RRF_RT_REG_EXPAND_SZ | RRF_NOEXPAND,&type,data,&size));
    assert(type==REG_EXPAND_SZ && Str(data)==L"%TEMP%");
    size = sizeof(data);
    assert(!RegGetValueW(hive,location,L"Unrelated",RRF_RT_REG_SZ,nullptr,data,&size) && Str(data)==L"keep");
    size = sizeof(data);
    assert(!RegGetValueW(hive,key,L"MokuReceipt",RRF_RT_REG_SZ,nullptr,data,&size) && Str(data)==L"prior");

    RegistryBackup removal;
    removal.capture(L"", L"Publisher", root, true);
    removal.markRemoval();
    assert(!RegDeleteKeyW(hive,key));
    removal.verify();
    // An unrelated new key with a matching subset is never ours to complete.
    assert(!RegSetKeyValueW(hive,key,L"EstimatedSize",REG_DWORD,&flag,sizeof(flag)));
    conflict([&]{ removal.restore(operation); });
    assert(!RegDeleteKeyW(hive,key));
    // A third party writing into a key being rebuilt must stop the next write.
    conflict([&]{ removal.restore(operation, []{ put(key,L"Other",L"unrelated"); }); });
    if (!RegGetValueW(hive,key,L"EstimatedSize",RRF_RT_REG_DWORD,nullptr,nullptr,&size)) {
        fprintf(stderr, "Merged original values into a changed key\n");
        return 88;
    }
    assert(!RegDeleteKeyW(hive,key));
    assert(interruptNext(removal)); // key created, no values yet
    conflict([&]{ removal.restore(other); });
    put(key,L"Other",L"unrelated");
    conflict([&]{ removal.restore(operation); });
    assert(RegGetValueW(hive,key,L"EstimatedSize",RRF_RT_REG_DWORD,nullptr,nullptr,&size)==ERROR_FILE_NOT_FOUND);
    assert(!RegDeleteKeyValueW(hive,key,L"Other"));
    assert(interruptNext(removal)); // first value written
    put(key,L"EstimatedSize",L"42"); // different type
    conflict([&]{ removal.restore(operation); });
    assert(RegGetValueW(hive,key,L"MokuReceipt",RRF_RT_REG_SZ,nullptr,nullptr,&size)==ERROR_FILE_NOT_FOUND);
    assert(!RegSetKeyValueW(hive,key,L"EstimatedSize",REG_DWORD,&flag,sizeof(flag)));
    assert(interruptNext(removal)); // all values present before completion
    assert(!interruptNext(removal));
    removal.restore(operation);
    size=sizeof(flag); flag=0;
    assert(!RegGetValueW(hive,key,L"EstimatedSize",RRF_RT_REG_DWORD,nullptr,&flag,&size) && flag==42);

    RegistryBackup racing;
    racing.capture(L"", L"Publisher", root, false);
    racing.expect(L"MokuReceipt",L"pending");
    put(key,L"MokuReceipt",L"theirs");
    conflict([&]{ racing.expect(L"MokuReceipt",L"second"); });
    conflict([&]{ racing.restore(); });
    size=sizeof(data);
    assert(!RegGetValueW(hive,key,L"MokuReceipt",RRF_RT_REG_SZ,nullptr,data,&size) && Str(data)==L"theirs");
    RegCloseKey(hive);

    RegistryBackup ini;
    ini.capture(argv[2],L"Publisher",root,false);
    ini.expect(L"",root);
    assert(WritePrivateProfileStringW(location,L"Default",root,argv[2]));
    ini.expect(L"InstallLocation",L"\"D:\\Test\"");
    assert(WritePrivateProfileStringW(key,L"InstallLocation",L"'\"D:\\Test\"'",argv[2]));
    assert(WritePrivateProfileStringW(location,L"Other",L"personal",argv[2]));
    ini.verify();
    ini.restore();
    assert(!GetPrivateProfileStringW(key,L"InstallLocation",nullptr,data,80,argv[2]));
    assert(GetPrivateProfileStringW(location,L"Other",nullptr,data,80,argv[2]) && Str(data)==L"personal");
}
`;
