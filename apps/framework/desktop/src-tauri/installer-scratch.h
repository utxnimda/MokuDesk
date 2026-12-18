// Included by installer-guard.cpp. These receipts are independent of pending.bin:
// the last maintenance transaction can commit while its images are still mapped.
namespace scratch {
enum class Image : DWORD { guard = 1, system, uninstaller };

const wchar_t* filename(Image kind) {
    switch (kind) {
        case Image::guard: return L"MokuGuard.dll";
        case Image::system: return L"System.dll";
        case Image::uninstaller: return L"Un.exe";
    }
    throw Failure{conflict, __LINE__};
}

// Accept just one NSIS-generated component, never an arbitrary saved path.
bool validFolder(const Str& name, Image kind) {
    const bool copy = kind == Image::uninstaller;
    const size_t start = copy ? 4 : 3;
    if (name.size() <= start + 4 || name.size() > start + 8 ||
        name.compare(name.size() - 4, 4, L".tmp") != 0) return false;
    if (copy ? name.compare(0, 4, L"~nsu") != 0 :
            name.compare(0, 2, L"ns") != 0 || name[2] < L'a' || name[2] > L'z') return false;
    return name.find_first_not_of(L"0123456789abcdefABCDEF", start) == name.size() - 4;
}

struct Temp {
    Directories dirs;
    Str root, rootId;

    Temp() {
        wchar_t path[MAX_PATH]{};
        const auto count = GetTempPathW(MAX_PATH, path);
        require(count > 3 && count < MAX_PATH && path[count - 1] == L'\\');
        root.assign(path, count - 1);
        if (isolatedRoot[0])
            require(equalPath(root, isolatedRoot) || equalPath(root, join(isolatedRoot, L"scratch")));
        require(dirs.pin(root, false));
        rootId = identity(dirs.pins.at(root), root, true);
    }
};

void checkMapping(HMODULE module, const Handle& file) {
    // The path reported by the loader alone may be stale after a rename.
    wchar_t mapped[1024]{}, actual[1024]{};
    const DWORD m = K32GetMappedFileNameW(GetCurrentProcess(), module, mapped, 1024);
    const DWORD n = GetFinalPathNameByHandleW(file.h, actual, 1024, FILE_NAME_NORMALIZED | VOLUME_NAME_NT);
    require(m && m < 1024 && m == n && equalPath(mapped, actual));
}

void remember(Image kind, HMODULE module, const Str& expected = {}) {
    wchar_t image[MAX_PATH]{};
    require(module != nullptr);
    const DWORD count = GetModuleFileNameW(module, image, MAX_PATH);
    require(count && count < MAX_PATH);
    Temp temp;
    const Str dir = parent(image);
    require(equalPath(parent(dir), temp.root));
    const Str name = dir.substr(temp.root.size() + 1);
    require(validFolder(name, kind) && temp.dirs.pin(dir, false));
    const auto path = join(dir, filename(kind));
    require(equalPath(image, path));
    auto file = inspect(path, false);
    const auto id = identity(file, path);
    checkMapping(module, file);
    const auto hash = digest(file);
    if (kind == Image::uninstaller) require(expected == hash);

    const auto receipt = join(journal.directory, L"scratch-" + token() + L".bin");
    Handle out(CreateFileW(receipt.c_str(), GENERIC_READ | GENERIC_WRITE | DELETE, 0, nullptr,
        CREATE_NEW, FILE_ATTRIBUTE_NORMAL | FILE_FLAG_OPEN_REPARSE_POINT, nullptr));
    require(out.valid());
    Frame record;
    record.put(L"MokuScratch/1");
    record.put(product);
    record.put(receipt);
    record.put(identity(out, receipt));
    record.number(GetCurrentProcessId());
    record.number(static_cast<DWORD>(kind));
    record.put(temp.root);
    record.put(temp.rootId);
    record.put(name);
    record.put(identity(temp.dirs.pins.at(dir), dir, true));
    record.put(id);
    record.put(hash);
    Journal codec; // independent DPAPI protection, never advance the transaction chain
    auto bytes = codec.protect(record.data, true);
    DWORD written = 0;
    require(WriteFile(out.h, bytes.data(), static_cast<DWORD>(bytes.size()), &written, nullptr)
        && written == bytes.size() && FlushFileBuffers(out.h));
}

bool exited(DWORD pid) {
    if (!pid || pid == GetCurrentProcessId()) return false;
    HANDLE owner = OpenProcess(SYNCHRONIZE, FALSE, pid);
    if (!owner) return GetLastError() == ERROR_INVALID_PARAMETER;
    Handle process(owner);
    // A live process with a recycled PID only postpones cleanup.
    return WaitForSingleObject(process.h, 0) == WAIT_OBJECT_0;
}

Handle exclusive(const Str& path) {
    // No wait for an occupied object. The next maintenance pass can try again.
    Handle file(CreateFileW(path.c_str(), GENERIC_READ | DELETE, 0, nullptr,
        OPEN_EXISTING, FILE_FLAG_OPEN_REPARSE_POINT, nullptr));
    require(file.valid(), conflict);
    return file;
}

void retire(const Str& receipt) {
    auto input = exclusive(receipt);
    const auto receiptId = identity(input, receipt);
    auto size = Journal::sizeOf(input);
    require(size > 0 && size <= 16384);
    Bytes bytes(static_cast<size_t>(size));
    DWORD read = 0;
    require(ReadFile(input.h, bytes.data(), static_cast<DWORD>(size), &read, nullptr) && read == size);
    Journal codec;
    Frame record{codec.protect(bytes, false)};
    require(record.get() == L"MokuScratch/1" && record.get() == product &&
        record.get() == receipt && record.get() == receiptId);
    const DWORD pid = record.number();
    const auto kind = static_cast<Image>(record.number());
    const auto leaf = filename(kind);
    Temp temp;
    require(equalPath(record.get(), temp.root) && record.get() == temp.rootId);
    const Str name = record.get(), directoryId = record.get(), id = record.get(), hash = record.get();
    require(record.done() && validFolder(name, kind) && hash.size() == 64);
    if (!exited(pid)) return;

    const Str dir = join(temp.root, name);
    if (temp.dirs.pin(dir, false)) {
        require(identity(temp.dirs.pins.at(dir), dir, true) == directoryId);
        const Str path = join(dir, leaf);
        if (!missing(path)) {
            auto file = exclusive(path);
            require(identity(file, path) == id && digest(file) == hash && identity(file, path) == id);
            dispose(file);
        }
    }
    dispose(input);
}

// Cleanup must not change the outcome of installation or journal recovery.
// An invalid, busy or unrecognised receipt and its subject are left untouched.
template<class Action> void attempt(Action action) noexcept {
    try { action(); }
    catch (const Failure& error) {
        wchar_t line[128]{};
        swprintf_s(line, L"MokuDesk: deferred NSIS image cleanup, check %d\n", error.line);
        OutputDebugStringW(line);
    }
    catch (...) { OutputDebugStringW(L"MokuDesk: unexpected error deferring NSIS image cleanup\n"); }
}

void begin() {
    attempt([] {
        // Enumerate only product receipts in the pinned maintenance directory.
        WIN32_FIND_DATAW item{};
        const auto pattern = join(journal.directory, L"scratch-{????????-????-????-????-????????????}.bin");
        HANDLE search = FindFirstFileW(pattern.c_str(), &item);
        if (search == INVALID_HANDLE_VALUE) {
            require(GetLastError() == ERROR_FILE_NOT_FOUND);
            return;
        }
        do {
            if (!(item.dwFileAttributes & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT)))
                attempt([&] { retire(join(journal.directory, item.cFileName)); });
        } while (FindNextFileW(search, &item));
        const DWORD error = GetLastError();
        FindClose(search);
        require(error == ERROR_NO_MORE_FILES);
    });
    attempt([] { remember(Image::guard, reinterpret_cast<HMODULE>(&__ImageBase)); });
    attempt([] { remember(Image::system, GetModuleHandleW(L"System.dll")); });
}
} // namespace scratch
