// Windows x86 NSIS plug-in. The reviewed build supplies a closed list of target
// names. A receipt can corroborate a target but cannot add a path or a command.
#include <windows.h>
#include <psapi.h>
#include <bcrypt.h>
#include <wincrypt.h>
#include <algorithm>
#include <cstdint>
#include <cstring>
#include <map>
#include <array>
#include <cstdlib>
#include <limits>
#include <set>
#include <string>
#include <vector>

extern "C" IMAGE_DOS_HEADER __ImageBase;

namespace {
using Str = std::wstring;
using std::to_wstring;
struct Input { const wchar_t *path, *kind, *digest; };
#include "guard-plan.h"

enum Error { ownership = 84, conflict = 85, changed = 86 };
struct Failure { int code, line; DWORD systemError = 0; };
void check(int line, bool ok, int code = ownership) {
    if (!ok) throw Failure{code, line};
}
#define require(...) check(__LINE__, __VA_ARGS__)

struct Handle {
    HANDLE h = INVALID_HANDLE_VALUE;
    Handle() = default;
    explicit Handle(HANDLE value) : h(value) {}
    Handle(const Handle&) = delete;
    Handle& operator=(Handle&& other) noexcept {
        if (valid()) CloseHandle(h);
        h = other.h;
        other.h = INVALID_HANDLE_VALUE;
        return *this;
    }
    Handle(Handle&& other) noexcept : h(other.h) { other.h = INVALID_HANDLE_VALUE; }
    ~Handle() { if (valid()) CloseHandle(h); }
    bool valid() const { return h != INVALID_HANDLE_VALUE; }
    void close() {
        require(CloseHandle(h) != FALSE, changed);
        h = INVALID_HANDLE_VALUE;
    }
};

bool equalPath(const Str& a, const Str& b) {
    return CompareStringOrdinal(a.c_str(), -1, b.c_str(), -1, TRUE) == CSTR_EQUAL;
}

bool missing(const Str& path) {
    if (GetFileAttributesW(path.c_str()) != INVALID_FILE_ATTRIBUTES) return false;
    DWORD error = GetLastError();
    require(error == ERROR_FILE_NOT_FOUND || error == ERROR_PATH_NOT_FOUND, conflict);
    return true;
}

Str identity(const Handle& file, const Str& path, bool directory = false) {
    FILE_ID_INFO id{};
    FILE_BASIC_INFO basic{};
    FILE_STANDARD_INFO standard{};
    require(GetFileInformationByHandleEx(file.h, FileIdInfo, &id, sizeof(id)) &&
        GetFileInformationByHandleEx(file.h, FileBasicInfo, &basic, sizeof(basic)) &&
        GetFileInformationByHandleEx(file.h, FileStandardInfo, &standard, sizeof(standard)), conflict);
    require(!(basic.FileAttributes & FILE_ATTRIBUTE_REPARSE_POINT) && !standard.DeletePending &&
        (directory ? standard.Directory : !standard.Directory && standard.NumberOfLinks == 1), conflict);
    wchar_t actual[1024]{};
    DWORD size = GetFinalPathNameByHandleW(file.h, actual, 1024, FILE_NAME_NORMALIZED | VOLUME_NAME_DOS);
    require(size && size < 1024 && equalPath(actual, L"\\\\?\\" + path), conflict);
    // Match the three signed 64-bit fields read by System::Call in MokuReadHostIdentity.
    int64_t words[2];
    std::memcpy(words, id.FileId.Identifier, sizeof(words));
    return L"v1:" + to_wstring(static_cast<int64_t>(id.VolumeSerialNumber)) + L":" +
        to_wstring(words[0]) + L":" + to_wstring(words[1]) + L":" + to_wstring(basic.CreationTime.QuadPart);
}

struct Hash {
    BCRYPT_ALG_HANDLE provider = nullptr;
    BCRYPT_HASH_HANDLE hash = nullptr;
    ~Hash() {
        if (hash) BCryptDestroyHash(hash);
        if (provider) BCryptCloseAlgorithmProvider(provider, 0);
    }
};

Str digest(const Handle& file) {
    Hash h;
    require(BCryptOpenAlgorithmProvider(&h.provider, BCRYPT_SHA256_ALGORITHM, nullptr, 0) == 0 &&
        BCryptCreateHash(h.provider, &h.hash, nullptr, 0, nullptr, 0, 0) == 0, conflict);
    unsigned char block[32768], bytes[32];
    DWORD n = 0;
    require(SetFilePointerEx(file.h, {}, nullptr, FILE_BEGIN) != FALSE, conflict);
    for (;;) {
        require(ReadFile(file.h, block, sizeof(block), &n, nullptr) != FALSE, conflict);
        if (!n) break;
        require(BCryptHashData(h.hash, block, n, 0) == 0, conflict);
    }
    require(BCryptFinishHash(h.hash, bytes, sizeof(bytes), 0) == 0, conflict);
    Str result;
    for (auto b : bytes) {
        result += L"0123456789abcdef"[b >> 4];
        result += L"0123456789abcdef"[b & 15];
    }
    return result;
}

Str join(const Str& base, Str name) {
    std::replace(name.begin(), name.end(), L'/', L'\\');
    return base + L"\\" + name;
}
Str parent(const Str& name) { return name.substr(0, name.rfind(L'\\')); }

struct Directories {
    void (*onCreate)(const Str&, const Str&) = nullptr;
    std::map<Str, Handle> pins;
    std::vector<std::pair<Str, Str>> created;
    // Deny delete sharing to prevent renames. Allow unrelated files to be
    // published under the same parent and recheck every pinned component.
    bool pin(const Str& path, bool create) {
        require(path.size() > 3 && path.size() < MAX_PATH &&
            path[1] == L':' && path[2] == L'\\' && GetDriveTypeW(path.substr(0, 3).c_str()) == DRIVE_FIXED);
        size_t start = 3;
        for (;;) {
            size_t end = path.find(L'\\', start);
            const Str component = path.substr(start, end - start);
            require(!component.empty() && component.find_first_of(L":/*?\"<>|") == Str::npos &&
                component.back() != L'.' && component.back() != L' ');
            const Str current = path.substr(0, end);
            bool made = false;
            if (!pins.count(current)) {
                if (missing(current)) {
                    if (!create) return false;
                    made = CreateDirectoryW(current.c_str(), nullptr) != FALSE;
                    // Another opener can win first creation of the lock directory.
                    require(made || GetLastError() == ERROR_ALREADY_EXISTS, changed);
                }
                Handle dir(CreateFileW(current.c_str(), FILE_LIST_DIRECTORY | FILE_READ_ATTRIBUTES,
                    FILE_SHARE_READ | FILE_SHARE_WRITE, nullptr,
                    OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT, nullptr));
                require(dir.valid());
                pins.emplace(current, std::move(dir));
            }
            auto id = identity(pins.at(current), current, true);
            if (made) {
                created.emplace_back(current, id);
                if (onCreate) onCreate(current, id);
            }
            if (end == Str::npos) return true;
            start = end + 1;
        }
    }
};

struct Registry {
    HKEY key = nullptr;
    Str section, ini;
    ~Registry() { if (key) RegCloseKey(key); }
    bool open(const Str& fixture) {
        ini = fixture;
        section = Str(L"Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\") + product;
        if (!ini.empty()) return !get(L"DisplayName").empty() || !get(L"MokuReceipt").empty();
        LSTATUS status = RegOpenKeyExW(HKEY_CURRENT_USER, section.c_str(), 0, KEY_READ | KEY_WOW64_64KEY, &key);
        if (status == ERROR_FILE_NOT_FOUND) return false;
        require(status == ERROR_SUCCESS);
        return true;
    }
    Str get(const Str& name) const {
        wchar_t value[1024]{};
        if (!ini.empty()) {
            require(GetPrivateProfileStringW(section.c_str(), name.c_str(), L"", value, 1024, ini.c_str()) < 1023);
        } else {
            DWORD size = sizeof(value), type = 0;
            LSTATUS status = RegQueryValueExW(key, name.c_str(), nullptr, &type, reinterpret_cast<BYTE*>(value), &size);
            if (status == ERROR_FILE_NOT_FOUND) return {};
            require(status == ERROR_SUCCESS && type == REG_SZ && size >= sizeof(wchar_t) &&
                value[size / sizeof(wchar_t) - 1] == 0 && (wcslen(value) + 1) * sizeof(wchar_t) == size);
        }
        return value;
    }

    // Never clear a subtree or take over an entry with unrelated values.
    // Capture all fields except the header, which changes to pending on upgrade.
    std::map<Str, Str> snapshot(size_t count) const {
        std::map<Str, Str> result;
        if (!ini.empty()) return result;
        DWORD children = 0, values = 0;
        require(RegQueryInfoKeyW(key, nullptr, nullptr, nullptr, &children, nullptr, nullptr,
            &values, nullptr, nullptr, nullptr, nullptr) == ERROR_SUCCESS && !children);
        std::set<Str> names = {L"DisplayName", L"DisplayIcon", L"DisplayVersion", L"Publisher",
            L"InstallLocation", L"UninstallString", L"MainBinaryName", L"MokuHostIdentity",
            L"MokuLink.start", L"MokuLink.desktop", L"MokuReceipt"};
        for (size_t i = 0; i < count; ++i) names.insert(L"MokuFile." + to_wstring(i));
        for (DWORD i = 0; i < values; ++i) {
            wchar_t buffer[64]{};
            DWORD length = 64, type = 0;
            require(RegEnumValueW(key, i, buffer, &length, nullptr, &type, nullptr, nullptr) == ERROR_SUCCESS);
            Str name(buffer, length);
            if (name == L"NoModify" || name == L"NoRepair" || name == L"EstimatedSize") {
                DWORD data = 0, bytes = sizeof(data);
                require(RegGetValueW(key, nullptr, name.c_str(), RRF_RT_REG_DWORD,
                    nullptr, &data, &bytes) == ERROR_SUCCESS && bytes == sizeof(data));
                require(name == L"EstimatedSize" || data == 1);
                result.emplace(name, to_wstring(data));
            } else {
                require(type == REG_SZ && names.erase(name));
                if (name != L"MokuReceipt") result.emplace(name, get(name));
            }
        }
        return result;
    }
};

#include "installer-registry.h"

std::vector<Str> fields(const Str& value, size_t count) {
    std::vector<Str> result;
    size_t start = 0;
    for (;;) {
        const auto end = value.find(L'|', start);
        result.push_back(value.substr(start, end - start));
        if (end == Str::npos) break;
        start = end + 1;
    }
    require(result.size() == count);
    return result;
}

Handle inspect(const Str& path, bool remove, bool waitForLauncher = false) {
    // A silent NSIS parent or a scanner can still be releasing the image.
    // Retry only acquisition. Always validate the handle actually acquired.
    const DWORD started = GetTickCount();
    const DWORD budget = waitForLauncher ? 4000 : 1000;
    for (;;) {
        Handle file(CreateFileW(path.c_str(), GENERIC_READ | (remove ? DELETE : 0),
            remove ? 0 : FILE_SHARE_READ, nullptr, OPEN_EXISTING, FILE_FLAG_OPEN_REPARSE_POINT, nullptr));
        if (file.valid()) return file;
        const DWORD error = GetLastError();
        if (error != ERROR_SHARING_VIOLATION || GetTickCount() - started >= budget)
            throw Failure{conflict, __LINE__, error};
        Sleep(100);
    }
}

void dispose(Handle& file) {
    FILE_DISPOSITION_INFO info{ TRUE };
    require(SetFileInformationByHandle(file.h, FileDispositionInfo, &info, sizeof(info)) != FALSE, changed);
    file.close();
}

void interruptAt(const char*);
void rememberAddition(const Str&, const Str&, const Str&);

// Copy only from the checked handle. CREATE_NEW must fail if another writer
// wins the vacancy. On failure, no cleanup is ever attempted by pathname.
Handle publish(const Handle& source, const Str& path, const Str& expected,
               const Handle* previous = nullptr) {
    Handle target(CreateFileW(path.c_str(), GENERIC_WRITE | GENERIC_READ | DELETE, 0, nullptr,
        CREATE_NEW, FILE_ATTRIBUTE_NORMAL, nullptr));
    require(target.valid(), changed);
    try {
        // NTFS can tunnel the original creation time to the replacement on
        // rename. Preserve it before journaling the new file's own ID so
        // publication and rollback agree even if the tunnel cache expires.
        if (previous) {
            FILETIME created{}, actual{};
            require(GetFileTime(previous->h, &created, nullptr, nullptr) &&
                    SetFileTime(target.h, &created, nullptr, nullptr) &&
                    GetFileTime(target.h, &actual, nullptr, nullptr) &&
                    CompareFileTime(&created, &actual) == 0, changed);
        }
        const auto id = identity(target, path);
        // A partial copy can never be confused with an owned complete file.
        FILE_DISPOSITION_INFO discard{TRUE};
        require(SetFileInformationByHandle(target.h, FileDispositionInfo, &discard, sizeof(discard)), changed);
        require(SetFilePointerEx(source.h, {}, nullptr, FILE_BEGIN) != FALSE, changed);
        BYTE block[32768];
        bool first = true;
        DWORD n = 0, written = 0;
        for (;;) {
            require(ReadFile(source.h, block, sizeof(block), &n, nullptr) != FALSE, changed);
            if (!n) break;
            require(WriteFile(target.h, block, n, &written, nullptr) && written == n, changed);
            if (first) interruptAt("copy");
            first = false;
        }
        require(FlushFileBuffers(target.h) && digest(target) == expected, changed);
        rememberAddition(path, id, expected);
        discard.DeleteFile = FALSE;
        require(SetFileInformationByHandle(target.h, FileDispositionInfo, &discard, sizeof(discard)), changed);
    } catch (...) {
        dispose(target);
        throw;
    }
    return target;
}

// A destination is never replaced. The handle continues to refer to the
// checked object even if another process immediately takes its former name.
void relocate(Handle& file, const Str& path) {
    require(path.size() < MAX_PATH, changed);
    const DWORD length = static_cast<DWORD>(path.size() * sizeof(wchar_t));
    alignas(FILE_RENAME_INFO) BYTE data[sizeof(FILE_RENAME_INFO) + MAX_PATH * sizeof(wchar_t)]{};
    auto info = reinterpret_cast<FILE_RENAME_INFO*>(data);
    info->FileNameLength = length;
    std::memcpy(info->FileName, path.data(), length);
    require(SetFileInformationByHandle(file.h, FileRenameInfo, info,
        static_cast<DWORD>(sizeof(FILE_RENAME_INFO)) + length) != FALSE, changed);
}

Str token() {
    GUID id{};
    wchar_t value[40]{};
    require(SUCCEEDED(CoCreateGuid(&id)) && StringFromGUID2(id, value, 40), 87);
    return value;
}

std::array<unsigned long, 3> versionParts(const Str& value) {
    std::array<unsigned long, 3> parts{};
    size_t start = 0;
    for (size_t i = 0; i < parts.size(); ++i) {
        auto end = value.find(L'.', start);
        require((end == Str::npos) == (i == 2));
        auto part = value.substr(start, end - start);
        require(!part.empty() && part.size() <= 9 && part.find_first_not_of(L"0123456789") == Str::npos);
        parts[i] = wcstoul(part.c_str(), nullptr, 10);
        start = end + 1;
    }
    return parts;
}

// An empty original denotes an object we created.
struct Change {
    Str original, at, id, hash;
    Handle file;
    bool readOnly = false;

    void validate() const {
        require(identity(file, at) == id && digest(file) == hash, changed);
    }
    void moveTo(Str destination) {
        relocate(file, destination);
        at.swap(destination);
        validate();
    }
    // Moving the still-exclusive staged handle cannot change its bytes. Check
    // the destination identity, then hash the newly acquired read handle.
    void publishTo(Str destination) {
        relocate(file, destination);
        at.swap(destination);
        require(identity(file, at) == id, changed);
        pinForReadback();
    }
    void pinForReadback() {
        file.close();
        readOnly = true;
        file = inspect(at, false);
        validate();
    }
    void undo() {
        if (readOnly || !file.valid()) {
            if (file.valid()) file.close();
            file = inspect(at, true);
        }
        validate();
        if (original.empty()) dispose(file);
        else if (original != at) moveTo(original);
    }
};

struct Target {
    Str path, id, hash;
    Handle file;
};

#include "installer-journal.h"
#include "installer-scratch.h"

void rememberAddition(const Str& path, const Str& id, const Str& hash) {
    if (journal.file.valid()) journal.add(path, id, hash);
}

struct State {
    Directories folders;
    Str root, rootId, priorHeader, version, fixture, publisher;
    Str subject = L"installation directory / registration";
    size_t priorCount = 0;
    std::map<Str, Str> registration;
    std::map<Str, Target> originals;
    std::vector<Change> additions, backups;
    RegistryBackup saved;
    Str backup, suffix, registrationHost;
    bool captured = false, committed = false;
    bool failAt(const char* name) const {
#ifdef MOKU_PRIVATE_TEST
        auto marker = join(parent(root), L"rollback-test.arm");
        if (!missing(marker)) {
            auto input = inspect(marker, false);
            char code[32]{};
            DWORD bytes = 0;
            require(ReadFile(input.h, code, sizeof(code), &bytes, nullptr) != FALSE, changed);
            return std::string(code, bytes) == name;
        }
#else
        (void)name;
#endif
        return false;
    }
    std::vector<Target> links;
    bool removing = false;
    bool inPlace = false;

    void binding(const Registry& reg) const {
        require(reg.get(L"DisplayName") == product && reg.get(L"DisplayVersion") == version &&
            reg.get(L"Publisher") == publisher &&
            (!fixture.empty() || equalPath(reg.get(L"DisplayIcon"), L"\"" + join(root, plan[0].path) + L"\"")) &&
            reg.get(L"MainBinaryName") == plan[0].path &&
            equalPath(reg.get(L"InstallLocation"), L"\"" + root + L"\"") &&
            equalPath(reg.get(L"UninstallString"), L"\"" + join(root, L"uninstall.exe") + L"\""));
    }

    void recheck(bool pending) const {
        Registry current;
        const bool found = current.open(fixture);
        require(found == !priorHeader.empty(), changed);
        if (!found) return;
        binding(current);
        require(current.get(L"MokuReceipt") == (pending ? L"pending" : priorHeader), changed);
        require(current.snapshot(priorCount) == registration, changed);
        require(identity(folders.pins.at(root), root, true) == rootId, changed);
    }

    // Never run an MSI maintenance command read from an unrelated registry
    // entry. An earlier WiX installation needs its own uninstall/repair flow.
    void rejectMsi(const Str& section) {
        for (HKEY hive : {HKEY_CURRENT_USER, HKEY_LOCAL_MACHINE}) {
            for (REGSAM view : {KEY_WOW64_64KEY, KEY_WOW64_32KEY}) {
                RegistryBackup::Key key;
                auto result = RegOpenKeyExW(hive, section.c_str(), 0, KEY_READ | view, &key.h);
                if (result == ERROR_FILE_NOT_FOUND) continue;
                require(result == ERROR_SUCCESS);
                for (DWORD i = 0; ; ++i) {
                    wchar_t name[256];
                    DWORD length = static_cast<DWORD>(std::size(name));
                    result = RegEnumKeyExW(key.h, i, name, &length, nullptr, nullptr, nullptr, nullptr);
                    if (result == ERROR_NO_MORE_ITEMS) break;
                    require(result == ERROR_SUCCESS);
                    if (length != 38 || name[0] != L'{' || name[37] != L'}') continue;
                    auto matches = [&](const wchar_t* field, const Str& value) {
                        wchar_t data[1024] = {};
                        DWORD size = sizeof(data);
                        return RegGetValueW(key.h, name, field, RRF_RT_REG_SZ, nullptr, data, &size)
                            == ERROR_SUCCESS && equalPath(data, value);
                    };
                    if (matches(L"DisplayName", product) && matches(L"Publisher", publisher)) {
                        subject = L"Windows Installer / WiX detected. Use the original MSI maintenance tool";
                        require(false);
                    }
                }
            }
        }
    }

    void begin(bool uninstall, const Str& directory, const Str& ini, const Str& executable) {
        removing = uninstall;
        root = directory;
        require(journal.lease.valid() && !equalPath(root, journal.directory) &&
            !equalPath(root.substr(0, journal.directory.size() + 1), journal.directory + L"\\") &&
            !equalPath(journal.directory.substr(0, root.size() + 1), root + L"\\"), 91);
        fixture = ini;
        inPlace = uninstall && equalPath(executable, join(root, L"uninstall.exe"));
        Registry old;
        const bool registered = old.open(fixture);
        if (!removing && fixture.empty()) rejectMsi(parent(old.section));
        require(registered || !removing);
        const bool exists = folders.pin(root, false);
        require(!failAt("denied"), 73);
        require(!failAt("dependency"), 1);
        require(!registered || exists);
        if (exists) rootId = identity(folders.pins.at(root), root, true);
        std::map<Str, std::vector<Str>> rows;
        if (registered) {
            priorHeader = old.get(L"MokuReceipt");
            const auto header = fields(priorHeader, 6);
            version = header[3];
            binding(old);
            require(versionParts(version) <= versionParts(packageVersion));
            require(header[0] == L"v1" && header[1].size() == 38 && header[2].size() == 64 &&
                !version.empty() && header[5] == rootId);
            if (uninstall) require(version == packageVersion && header[2] == manifestHash);
            size_t n = 0;
            for (; n <= std::size(plan) && to_wstring(n) != header[4]; ++n) {}
            require(n >= 3 && n <= std::size(plan));
            if (uninstall) require(n == std::size(plan));
            for (size_t i = 0; i < n; ++i) {
                auto row = fields(old.get(L"MokuFile." + to_wstring(i)), 6);
                require(row[0] == header[1] && row[4].size() == 64 &&
                    (row[5] == L"new" || row[5] == L"existing"));
                if (uninstall) require(row[2] == plan[i].path);
                require(rows.emplace(row[2], row).second);
            }
            require(rows.count(plan[0].path) && rows.count(L"uninstall.exe"));
            require(rows.at(plan[0].path)[3] == old.get(L"MokuHostIdentity"), 82);
            registrationHost = rows.at(plan[0].path)[3];
            priorCount = n;
            registration = old.snapshot(n);
        }
        // The package, never the receipt, chooses what may be opened.
        for (const auto& item : plan) {
            Str key = item.path;
            subject = key;
            const auto path = join(root, key);
            require(path.size() < MAX_PATH);
            const bool present = exists && folders.pin(parent(path), false) && !missing(path);
            const auto row = rows.find(key);
            if (row == rows.end()) {
                require(!present && !uninstall, conflict);
                continue;
            }
            const auto& entry = row->second;
            require(entry[1] == item.kind);
            if (uninstall && item.digest[0]) require(entry[4] == item.digest);
            if (uninstall && key == plan[0].path) {
                // The existing host hook verifies the same identity, content and
                // disposition on one handle. Preserve its busy and retry semantics.
                if (present) {
                    Handle host(CreateFileW(path.c_str(), FILE_READ_ATTRIBUTES, FILE_SHARE_READ | FILE_SHARE_WRITE |
                        FILE_SHARE_DELETE, nullptr, OPEN_EXISTING, FILE_FLAG_OPEN_REPARSE_POINT, nullptr));
                    require(host.valid(), 79);
                    require(identity(host, path) == entry[3], 82);
                }
            } else {
                require(present, conflict);
                const bool uninstaller = key == L"uninstall.exe";
                auto file = inspect(path, !(inPlace && uninstaller), uninstall && !inPlace && uninstaller);
                require(identity(file, path) == entry[3] && digest(file) == entry[4], conflict);
                originals.emplace(key, Target{path, entry[3], entry[4], std::move(file)});
            }
            rows.erase(row);
        }
        // Renames and retired entries require an explicit migration plan. Never
        // derive a deletion path from MainBinaryName or an unknown historical row.
        require(rows.empty());
        saved.capture(fixture, publisher, root, removing);
        captured = true;
        additions.reserve(std::size(plan) + 2);
        backups.reserve(std::size(plan) + 2);
    }

    // Probe the actual destination with a private object before retiring a
    // single original. A successful free-space check cannot reserve the space.
    void prepare(ULONGLONG bytes) {
        subject = L"target volume";
        require(folders.pin(root, true), 87);
        if (rootId.empty()) rootId = identity(folders.pins.at(root), root, true);
        ULARGE_INTEGER available{};
        require(!failAt("space") && GetDiskFreeSpaceExW(root.c_str(), &available, nullptr, nullptr)
            && bytes <= available.QuadPart, 87);
        suffix = token();
        backup = join(root, L".moku-backup-" + suffix);
        journal.start(root, rootId, suffix, saved, folders);
        folders.onCreate = [](const Str& path, const Str& id) { journal.event({L"directory", path, id}); };
        require(missing(backup) && folders.pin(backup, true) && !folders.created.empty()
                && folders.created.back().first == backup, 87);
        auto probePath = join(backup, L".probe");
        Handle probe(CreateFileW(probePath.c_str(), GENERIC_READ | GENERIC_WRITE | DELETE, 0,
            nullptr, CREATE_NEW, FILE_ATTRIBUTE_NORMAL | FILE_FLAG_DELETE_ON_CLOSE, nullptr));
        require(probe.valid(), 87);
        auto probeId = identity(probe, probePath);
        auto moved = join(backup, L".moved");
        require(!failAt("volume"), 87);
        relocate(probe, moved);
        require(identity(probe, moved) == probeId, 87);
        probe.close();
        require(missing(moved), 87);
    }

    void stage(const Str& staging) {
        require(!removing && captured);
        Directories stageDirs;
        std::vector<Handle> sources;
        std::vector<Str> hashes;
        ULONGLONG bytes = 0;
        for (const auto& item : plan) {
            subject = item.path;
            auto path = join(staging, item.path);
            require(stageDirs.pin(parent(path), false));
            auto file = inspect(path, true);
            identity(file, path);
            auto hash = digest(file);
            require(!item.digest[0] || hash == item.digest, conflict);
            LARGE_INTEGER size{};
            require(GetFileSizeEx(file.h, &size) && size.QuadPart >= 0 &&
                    static_cast<ULONGLONG>(size.QuadPart) <= MAXULONGLONG - bytes, 87);
            bytes += size.QuadPart;
            hashes.push_back(hash);
            sources.push_back(std::move(file));
        }
        // The source handles belong to this NSIS extraction only. All plan
        // entries were checked before arming deletion. A crash now releases
        // the extracted payload without ever scanning the user's temp folder.
        FILE_DISPOSITION_INFO discard{TRUE};
        for (const auto& file : sources) {
            require(SetFileInformationByHandle(file.h, FileDispositionInfo, &discard, sizeof(discard)), changed);
        }
        recheck(false);
        prepare(bytes);
        for (size_t i = 0; i < std::size(plan); ++i) {
            subject = plan[i].path;
            const Str path = join(root, subject);
            require(folders.pin(parent(path), true), 87);
            const auto old = originals.find(subject);
            if (old == originals.end()) require(missing(path), conflict);
            Str staged = join(backup, L".new-" + to_wstring(i));
            auto file = publish(sources[i], staged, hashes[i],
                                old == originals.end() ? nullptr : &old->second.file);
            additions.push_back({{}, staged, identity(file, staged), hashes[i], std::move(file)});
        }
    }

    void retire(Target& target, const Str& destination) {
        require(folders.pin(parent(destination), true), changed);
        require(identity(target.file, target.path) == target.id, changed);
        // The preflight handle denies writes and deletion until we move it.
        // The backup and the final commit are both independently rehashed.
        backups.push_back({target.path, target.path, target.id, target.hash, std::move(target.file)});
        journal.retire(backups.back(), destination);
        backups.back().moveTo(destination);
        interruptAt("retired");
    }

    void retireHost(const Str& value) {
        require(removing && captured && !backup.empty());
        HANDLE duplicate = nullptr;
        auto source = reinterpret_cast<HANDLE>(static_cast<uintptr_t>(wcstoull(value.c_str(), nullptr, 10)));
        require(DuplicateHandle(GetCurrentProcess(), source, GetCurrentProcess(), &duplicate,
            0, FALSE, DUPLICATE_SAME_ACCESS) != FALSE, 79);
        Handle host(duplicate);
        subject = plan[0].path;
        Str path = join(root, subject);
        require(identity(host, path) == registrationHost, 82);
        require(digest(host) == plan[0].digest, 83);
        recheck(false);
        Target original{path, registrationHost, plan[0].digest, std::move(host)};
        retire(original, join(backup, subject));
    }

    void install() {
        require(!removing && additions.size() == std::size(plan));
        recheck(true);
        for (size_t i = 0; i < std::size(plan); ++i) {
            subject = plan[i].path;
            auto path = join(root, subject);
            require(folders.pin(parent(path), false), changed);
            auto old = originals.find(subject);
            if (old != originals.end()) {
                retire(old->second, join(backup, subject));
#ifdef MOKU_PRIVATE_TEST
                if (subject == L"opendesk-worker.exe" && failAt("conflict")) {
                    const Str incoming = join(parent(root), L"rollback-test.new");
                    require(MoveFileW(incoming.c_str(), path.c_str()) != FALSE, changed);
                }
#endif
            }
            journal.event({L"publish", path});
            additions[i].publishTo(path);
            require(i != 2 || !failAt("publish"), changed);
        }
    }

    void checkLink(const Str& name, const Str& directory) {
        subject = name + L" shortcut";
        // A missing receipt or a changed shortcut belongs to the user.
        Registry reg;
        require(reg.open(fixture));
        const auto record = reg.get(L"MokuLink." + name);
        if (record.empty()) return;
        const auto row = fields(record, 3);
        if (row[0] != rootId || !folders.pin(directory, false)) return;
        auto path = join(directory, Str(product) + L".lnk");
        if (missing(path)) return;
        auto file = inspect(path, true);
        if (identity(file, path) != row[1] || digest(file) != row[2]) return;
        links.push_back(Target{path, row[1], row[2], std::move(file)});
    }

    Str createLink(const Str& directory, const Str& source) {
        // NSIS created the shortcut next to this loaded plug-in. Only consume
        // those two scratch names, never a link in the actual user profile.
        wchar_t module[MAX_PATH]{};
        DWORD count = GetModuleFileNameW(reinterpret_cast<HMODULE>(&__ImageBase), module, MAX_PATH);
        require(count && count < MAX_PATH);
        const auto scratch = parent(module);
        Directories pinned;
        require(pinned.pin(scratch, false) &&
                (equalPath(source, join(scratch, L"start.lnk")) ||
                 equalPath(source, join(scratch, L"desktop.lnk"))));
        auto input = inspect(source, true);
        identity(input, source);
        auto hash = digest(input);
        FILE_DISPOSITION_INFO discard{TRUE};
        require(SetFileInformationByHandle(input.h, FileDispositionInfo, &discard, sizeof(discard)), changed);
        if (!folders.pin(directory, false)) return {};
        const Str path = join(directory, Str(product) + L".lnk");
        if (!missing(path)) return {};
        auto file = publish(input, path, hash);
        auto id = identity(file, path);
        if (!committed) {
            additions.push_back({{}, path, id, hash, std::move(file)});
            additions.back().pinForReadback();
            require(!failAt("shortcut"), changed);
        }
        return rootId + L"|" + id + L"|" + hash;
    }

    void remove() {
        require(removing);
        subject = L"installation registration";
        recheck(false);
        for (auto& link : links) {
            subject = L"shortcut";
            require(identity(link.file, link.path) == link.id, changed);
            // Desktop and Start may be on a different fixed volume.
            retire(link, join(parent(link.path), L".moku-link-" + suffix));
        }
        // The recovery entry is the last file. Never retry a removal by name.
        for (const auto& item : plan) {
            const Str key = item.path;
            if (key == plan[0].path || (inPlace && key == L"uninstall.exe")) continue;
            subject = key;
            if (key == L"uninstall.exe") {
                recheck(false);
                for (auto& [name, previous] : originals) {
                    if (name == key) continue;
                    subject = name;
                    require(missing(previous.path), changed);
                }
                subject = key;
            }
            auto& target = originals.at(key);
            require(identity(target.file, target.path) == target.id, changed);
            retire(target, join(backup, key));
            require(backups.size() - links.size() != 3 || !failAt("remove"), changed);
#ifdef MOKU_PRIVATE_TEST
            const Str marker = join(parent(root), L"resource-recreate.arm");
            if (!missing(marker)) {
                auto arm = inspect(marker, false);
                char selected[20]{};
                DWORD bytes = 0;
                require(ReadFile(arm.h, selected, sizeof(selected) - 1, &bytes, nullptr) != FALSE, changed);
                const std::string which(selected, bytes);
                if ((which == "worker" && key == L"opendesk-worker.exe") ||
                    (which == "library" && key == L"_internal/base_library.zip") ||
                    (which == "manifest" && key == L"bundled-modules/app-manifest.json") ||
                    (which == "uninstaller" && key == L"uninstall.exe")) {
                    const Str incoming = join(parent(root), L"resource-recreate.new");
                    require(MoveFileW(incoming.c_str(), target.path.c_str()) != FALSE, changed);
                }
            }
#endif
            require(missing(target.path), changed);
        }
        recheck(false);
    }

    // Empty directories have no ownership receipt of their own. Only prune
    // directories created by this operation, after checking their original IDs.
    void prune(bool undo, Str& issue) {
        for (auto it = folders.created.rbegin(); it != folders.created.rend(); ++it) {
            const auto& [path, id] = *it;
            if (!undo && path != backup && path.find(backup + L"\\") != 0) continue;
            try {
                folders.pins.erase(path);
                Handle dir(CreateFileW(path.c_str(), DELETE | FILE_READ_ATTRIBUTES, 0, nullptr, OPEN_EXISTING,
                    FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT, nullptr));
                require(dir.valid() && identity(dir, path, true) == id, 88);
                dispose(dir);
            } catch (...) {
                if (issue.empty()) issue = path;
            }
        }
    }

    void rollback() {
        if (!captured || committed) return;
        Str issue;
        // Do not let a conflict with one path prevent restoration of the rest.
        for (auto* list : {&additions, &backups}) {
            for (auto it = list->rbegin(); it != list->rend(); ++it) {
                try {
                    it->undo();
                    interruptAt("rollback");
                } catch (...) {
                    if (issue.empty()) issue = it->original.empty() ? it->at : it->original;
                    if (!it->original.empty()) issue += L" (original: " + it->at + L")";
                }
            }
        }
        try {
            saved.restore(suffix);
        } catch (...) {
            if (issue.empty()) issue = L"installation registration";
        }
        prune(true, issue);
        captured = false;
        if (issue.empty()) journal.finish();
        if (!issue.empty()) {
            subject = issue + L". Inspect the installation and use the trusted setup to retry.";
            require(false, 88);
        }
    }

    void commit() {
        subject = L"installation registration";
        require(captured && !committed);
        require(removing || !failAt("registration"), 74);
        saved.verify();
        if (removing) interruptAt("unregistered");
        require(!removing || !failAt("unregistered"), 76);
        for (const auto& item : additions) {
            subject = item.at;
            item.validate();
        }
        for (const auto& item : backups) {
            subject = item.at;
            item.validate();
        }
        // After this boundary it is unsafe to undo: some backups may be gone.
        journal.decide();
        committed = true;
        Str issue;
        for (auto& item : backups) {
            try {
                dispose(item.file);
                interruptAt("cleanup");
            } catch (...) {
                if (issue.empty()) issue = item.at;
            }
        }
        const bool originalsGone = issue.empty();
        prune(false, issue);
        // A non-empty directory belongs to whoever placed data there. There
        // is no owned object left to replay once all verified originals are gone.
        if (originalsGone) journal.finish();
        if (!issue.empty()) {
            subject = L"committed, cleanup incomplete: " + issue;
            require(false, 89);
        }
    }
};

State state;

// Minimal Unicode NSIS plug-in ABI. /NOUNLOAD keeps the validated handles
// alive across the section. Closing the installer also releases every handle.
struct Stack { Stack* next; wchar_t value[1]; };
struct Args {
    int limit;
    Stack** top;
    Str take() {
        auto node = *top;
        require(node != nullptr);
        Str value(node->value);
        *top = node->next;
        GlobalFree(node);
        return value;
    }
    void put(const Str& result) {
        auto node = static_cast<Stack*>(GlobalAlloc(GPTR, sizeof(Stack) + limit * sizeof(wchar_t)));
        if (!node) return;
        lstrcpynW(node->value, result.c_str(), limit);
        node->next = *top;
        *top = node;
    }
};
template<class Action> void invoke(Args args, Action action) {
    try { action(args); args.put(L"0"); }
    catch (const Failure& failure) {
        const Str detail = failure.systemError ? L", Win32 " + to_wstring(failure.systemError) : L"";
        args.put(state.subject + L" (check " + to_wstring(failure.line) + detail + L")");
        args.put(to_wstring(failure.code));
    }
    catch (...) { args.put(state.subject); args.put(L"86"); }
}
} // namespace

#define NSIS_ACTION(name) extern "C" __declspec(dllexport) void __cdecl name(HWND, int limit, wchar_t*, Stack** top, void*)
NSIS_ACTION(Acquire) {
    invoke({limit,top}, [](Args& args) {
        auto local = args.take(), publisher = args.take(), ini = args.take();
        auto desktop = args.take(), programs = args.take();
        state.subject = L"Maintenance is busy or the journal is unavailable";
        journal.acquire(local, desktop, programs);
        scratch::begin();
        interruptAt("pause");
        try {
            journal.recover(publisher, ini, state.subject);
        } catch (...) {
            require(false, 91);
        }
    });
}
NSIS_ACTION(Release) {
    if (state.committed && !journal.file.valid()) journal.lease = Handle{};
}
NSIS_ACTION(Begin) {
    invoke({limit,top}, [](Args& args) {
        auto mode = args.take(), root = args.take(), ini = args.take(), exe = args.take();
        auto desktop = args.take(), programs = args.take();
        state.publisher = args.take();
        state.begin(mode == L"uninstall", root, ini, exe);
        if (state.removing && !state.inPlace) {
            scratch::attempt([] {
                scratch::remember(scratch::Image::uninstaller, GetModuleHandleW(nullptr),
                    state.originals.at(L"uninstall.exe").hash);
            });
        }
        if (state.removing && ini.empty()) {
            state.checkLink(L"desktop", desktop);
            state.checkLink(L"start", programs);
        }
        if (state.removing) state.prepare(0);
    });
}
NSIS_ACTION(Stage) {
    invoke({limit,top}, [](Args& args) { state.stage(args.take()); });
}
NSIS_ACTION(RetireHost) {
    invoke({limit,top}, [](Args& args) { state.retireHost(args.take()); });
}
NSIS_ACTION(Expect) {
    invoke({limit,top}, [](Args& args) {
        auto name = args.take(), value = args.take();
        state.subject = L"registration " + name;
        state.saved.expect(name, value);
        journal.expect(name, state.saved);
    });
}
NSIS_ACTION(BeforeUnregister) {
    invoke({limit,top}, [](Args&) { state.saved.markRemoval(); journal.unregister(); });
}
NSIS_ACTION(Rollback) {
    invoke({limit,top}, [](Args&) { state.rollback(); });
}
NSIS_ACTION(Commit) {
    invoke({limit,top}, [](Args&) { state.commit(); });
}
NSIS_ACTION(Publish) {
    invoke({limit,top}, [](Args&) { state.install(); });
}
NSIS_ACTION(RemoveOwned) {
    invoke({limit,top}, [](Args&) { state.remove(); });
}
NSIS_ACTION(Shortcut) {
    Args args{limit,top};
    try {
        const auto directory = args.take(), source = args.take();
        args.put(state.createLink(directory, source));
    } catch (...) {
        args.put(L"conflict");
    }
}
