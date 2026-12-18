// Included inside installer-guard.cpp. Only this package's reviewed plan may
// supply file names. The journal is data, never a source of repair commands.
using Bytes = std::vector<BYTE>;

struct Frame {
    Bytes data;
    size_t offset = 0;
    void number(DWORD n) {
        auto p = reinterpret_cast<const BYTE*>(&n);
        data.insert(data.end(), p, p + sizeof(n));
    }
    DWORD number() {
        DWORD n;
        require(data.size() - offset >= sizeof(n), 91);
        std::memcpy(&n, data.data() + offset, sizeof(n));
        offset += sizeof(n);
        return n;
    }
    void put(const Str& value) {
        require(value.size() <= 32768, 91);
        number(static_cast<DWORD>(value.size()));
        auto p = reinterpret_cast<const BYTE*>(value.data());
        data.insert(data.end(), p, p + value.size() * sizeof(wchar_t));
    }
    Str get() {
        auto count = number();
        require(count <= 32768 && count * sizeof(wchar_t) <= data.size() - offset, 91);
        Str value(count, L'\0');
        std::memcpy(value.data(), data.data() + offset, count * sizeof(wchar_t));
        offset += count * sizeof(wchar_t);
        require(value.find(L'\0') == Str::npos, 91);
        return value;
    }
    void value(const RegistryBackup::Value& item) {
        number(item.type);
        number(static_cast<DWORD>(item.bytes.size()));
        data.insert(data.end(), item.bytes.begin(), item.bytes.end());
    }
    RegistryBackup::Value value() {
        DWORD type = number(), length = number();
        require(length <= 65536 && length <= data.size() - offset, 91);
        auto p = data.data() + offset;
        offset += length;
        return {type, Bytes(p, p + length)};
    }
    bool done() const { return offset == data.size(); }
};

// Only private, registry-redirected test packages contain interruption probes.
// No process is looked up or terminated by name.
void interruptAt(const char* point) {
#ifdef MOKU_PRIVATE_TEST
    auto arm = join(isolatedRoot, L"interrupt.arm");
    if (missing(arm)) return;
    auto input = inspect(arm, false);
    identity(input, arm);
    char probe[40]{};
    DWORD size = 0;
    require(ReadFile(input.h, probe, sizeof(probe), &size, nullptr), 91);
    input.close();
    if (std::string(probe, size) != point) return;
    Handle marker(CreateFileW(join(isolatedRoot, L"interrupted.ok").c_str(),
        GENERIC_WRITE, 0, nullptr, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, nullptr));
    require(marker.valid(), 91);
    marker.close();
    if (std::string(point) == "pause") {
        for (int n = 0; n < 1200; ++n) {
            if (missing(arm)) return;
            Sleep(50);
        }
    }
    ExitProcess(92);
#else
    (void)point;
#endif
}

struct Journal {
    Directories outside;
    Handle lease, file;
    Str directory, pending, desktop, programs;
    Bytes chain;
    bool sealed = false;

    void acquire(const Str& local, const Str& desk, const Str& menu) {
        desktop = desk.substr(0, desk.size() - 1);
        programs = menu.substr(0, menu.size() - 1);
        directory = join(isolatedRoot[0] ? Str(isolatedRoot) : local, Str(L".moku-maintenance-") + product);
        pending = join(directory, L"pending.bin");
        require(outside.pin(directory, true), 91);
        auto path = join(directory, L"lock");
        lease = Handle(CreateFileW(path.c_str(), GENERIC_READ | GENERIC_WRITE, 0, nullptr,
            OPEN_ALWAYS, FILE_FLAG_OPEN_REPARSE_POINT, nullptr));
        require(lease.valid(), GetLastError() == ERROR_SHARING_VIOLATION ? 90 : 91);
        identity(lease, path);
    }

    // Each length-delimited record is protected for this Windows user. Bind
    // records to the previous protected trailer so reordering fails closed.
    Bytes protect(Bytes& input, bool encrypt) {
        DATA_BLOB source{static_cast<DWORD>(input.size()), input.data()};
        DATA_BLOB entropy{static_cast<DWORD>(chain.size()), chain.data()};
        DATA_BLOB output{};
        auto previous = chain.empty() ? nullptr : &entropy;
        BOOL ok = encrypt
            ? CryptProtectData(&source, nullptr, previous, nullptr, nullptr, CRYPTPROTECT_UI_FORBIDDEN, &output)
            : CryptUnprotectData(&source, nullptr, previous, nullptr, nullptr, CRYPTPROTECT_UI_FORBIDDEN, &output);
        require(ok != 0, 91);
        Bytes result(output.pbData, output.pbData + output.cbData);
        LocalFree(output.pbData);
        const auto& cipher = encrypt ? result : input;
        require(cipher.size() >= 32, 91);
        chain.assign(cipher.end() - 32, cipher.end());
        return result;
    }
    // An authenticated prefix can still be missing the final commit decision.
    // Keep a second, independently opened witness in the exclusively held lock.
    static LONGLONG sizeOf(const Handle& handle) {
        LARGE_INTEGER size{};
        require(GetFileSizeEx(handle.h, &size), 91);
        return size.QuadPart;
    }
    void sealTail() {
        const auto length = sizeOf(file);
        BYTE stamp[40];
        std::memcpy(stamp, &length, sizeof(length));
        std::memcpy(stamp + sizeof(length), chain.data(), 32);
        DWORD count = 0;
        require(SetFilePointerEx(lease.h, {}, nullptr, FILE_BEGIN) &&
            WriteFile(lease.h, stamp, sizeof(stamp), &count, nullptr) && count == sizeof(stamp) &&
            FlushFileBuffers(lease.h), 91);
    }
    void checkTail(LONGLONG length) {
        if (sizeOf(lease) == 0) return; // initial creation or final retirement
        BYTE stamp[40], actual[32];
        DWORD count = 0;
        LARGE_INTEGER pos{};
        require(sizeOf(lease) == sizeof(stamp) &&
            ReadFile(lease.h, stamp, sizeof(stamp), &count, nullptr) && count == sizeof(stamp), 91);
        std::memcpy(&pos.QuadPart, stamp, sizeof(pos.QuadPart));
        // The process can die after flushing a frame but before sealing it.
        // Accept only a matching prefix plus independently authenticated frames.
        require(pos.QuadPart >= 32 && pos.QuadPart <= length, 91);
        pos.QuadPart -= 32;
        require(SetFilePointerEx(file.h, pos, nullptr, FILE_BEGIN) &&
            ReadFile(file.h, actual, sizeof(actual), &count, nullptr) && count == sizeof(actual) &&
            !std::memcmp(actual, stamp + sizeof(pos.QuadPart), sizeof(actual)) &&
            SetFilePointerEx(file.h, {}, nullptr, FILE_BEGIN), 91);
    }
    void append(Frame record) {
        require(file.valid() && !sealed, 91);
        auto bytes = protect(record.data, true);
        DWORD length = static_cast<DWORD>(bytes.size()), count = 0;
        require(length <= 4 * 1024 * 1024 &&
            WriteFile(file.h, &length, sizeof(length), &count, nullptr) && count == sizeof(length) &&
            WriteFile(file.h, bytes.data(), length, &count, nullptr) && count == length &&
            FlushFileBuffers(file.h), 91);
        sealTail();
    }
    void event(std::initializer_list<Str> fields) {
        Frame f;
        for (const auto& field : fields) f.put(field);
        append(std::move(f));
    }
    void start(const Str& root, const Str& id, const Str& suffix, const RegistryBackup& saved,
               const Directories& dirs) {
        require(lease.valid() && missing(pending), 91);
        file = Handle(CreateFileW(pending.c_str(), GENERIC_READ | GENERIC_WRITE | DELETE,
            0, nullptr, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, nullptr));
        require(file.valid(), 91);
        identity(file, pending);
        chain.clear();
        sealed = false;
        Frame f;
        f.put(L"Moku/1"); f.put(product); f.put(manifestHash); f.put(root); f.put(id); f.put(suffix);
        f.put(saved.ini); f.put(desktop); f.put(programs);
        f.number(saved.removing); f.number(saved.hadVendor); f.number(saved.hadLocation); f.number(saved.hadEntry);
        f.number(static_cast<DWORD>(saved.original.size()));
        for (const auto& [name, value] : saved.original) { f.put(name); f.value(value); }
        f.number(static_cast<DWORD>(dirs.created.size()));
        for (const auto& item : dirs.created) { f.put(item.first); f.put(item.second); }
        append(std::move(f));
        interruptAt("intent");
    }
    void add(const Str& path, const Str& id, const Str& hash) { event({L"add", path, id, hash}); }
    void retire(const Change& old, const Str& destination) {
        event({L"retire", old.original, destination, old.id, old.hash});
    }
    void expect(const Str& name, const RegistryBackup& saved) {
        if (!file.valid()) return; // optional completion-page shortcut
        Frame f;
        f.put(L"expect"); f.put(name); f.value(saved.expected.at(name));
        append(std::move(f));
        if (name == L"DisplayVersion") interruptAt("partial-registry");
    }
    void unregister() { event({L"unregister"}); }
    void decide() {
        interruptAt("before-commit");
        event({L"commit"});
        sealed = true;
        interruptAt("committed");
    }
    void finish() {
        if (!file.valid()) return;
        require(SetFilePointerEx(lease.h, {}, nullptr, FILE_BEGIN) && SetEndOfFile(lease.h)
            && FlushFileBuffers(lease.h), 91);
        dispose(file);
    }
    void recover(const Str& publisher, const Str& ini, Str& subject);
};

Journal journal;

// Reconstruct only the declared paths for the exact build. Read and authenticate
// the entire stream first. No partial replay, guessed path or filename search.
void Journal::recover(const Str& publisher, const Str& ini, Str& subject) {
    if (missing(pending)) {
        require(sizeOf(lease) == 0, 91);
        return;
    }
    subject = pending;
    file = Handle(CreateFileW(pending.c_str(), GENERIC_READ | GENERIC_WRITE | DELETE, 0,
        nullptr, OPEN_EXISTING, FILE_FLAG_OPEN_REPARSE_POINT, nullptr));
    require(file.valid(), 91);
    identity(file, pending);
    LARGE_INTEGER length{};
    require(GetFileSizeEx(file.h, &length) && length.QuadPart > 0 && length.QuadPart <= 32*1024*1024, 91);
    checkTail(length.QuadPart);
    LONGLONG left = length.QuadPart;
    auto next = [&]() {
        DWORD size = 0, count = 0;
        require(ReadFile(file.h, &size, sizeof(size), &count, nullptr) && count == sizeof(size) &&
            size > 0 && size <= 4*1024*1024 && left >= sizeof(size) + size, 91);
        Bytes cipher(size);
        require(ReadFile(file.h, cipher.data(), size, &count, nullptr) && count == size, 91);
        left -= sizeof(size) + size;
        return Frame{protect(cipher, false)};
    };
    auto initial = next();
    require(initial.get() == L"Moku/1" && initial.get() == product && initial.get() == manifestHash, 91);
    const Str root = initial.get(), id = initial.get(), suffix = initial.get();
    GUID guid{};
    require(suffix.size() == 38 && SUCCEEDED(CLSIDFromString(suffix.c_str(), &guid)) &&
        initial.get() == ini && initial.get() == desktop && initial.get() == programs, 91);
    if (isolatedRoot[0]) require(root == join(isolatedRoot, L"installed"), 91);
    const Str backup = join(root, L".moku-backup-" + suffix);
    RegistryBackup reg;
    reg.captured = true;
    reg.ini = ini;
    reg.vendor = L"Software\\" + publisher;
    reg.location = join(reg.vendor, product);
    reg.entry = Str(L"Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\") + product;
    reg.installRoot = root;
    reg.removing = initial.number() != 0;
    reg.hadVendor = initial.number() != 0;
    reg.hadLocation = initial.number() != 0;
    reg.hadEntry = initial.number() != 0;
    for (auto n = initial.number(); n; --n) {
        auto name = initial.get();
        require(reg.original.emplace(name, initial.value()).second, 91);
    }
    reg.expected = reg.original;

    std::map<Str, Str> destinations, staged;
    std::set<Str> allowed{root, backup};
    for (size_t i = 0; i < std::size(plan); ++i) {
        auto path = join(root, plan[i].path);
        auto dest = join(backup, plan[i].path);
        destinations.emplace(path, dest);
        staged.emplace(join(backup, L".new-" + to_wstring(i)), path);
        for (auto dir : {parent(path), parent(dest)}) {
            while (dir.size() > root.size()) {
                allowed.insert(dir);
                dir = parent(dir);
            }
        }
    }
    for (const auto& dir : {desktop, programs}) {
        auto path = join(dir, Str(product) + L".lnk");
        destinations.emplace(path, join(dir, L".moku-link-" + suffix));
        staged.emplace(path, path);
    }
    Directories pins;
    for (auto n = initial.number(); n; --n) {
        auto path = initial.get();
        require(path == root || root.find(path + L"\\") == 0, 91);
        pins.created.emplace_back(path, initial.get());
    }
    require(initial.done(), 91);
    struct Entry { Str path, dest, id, hash; };
    std::vector<Entry> added, moved;
    std::set<Str> published;
    bool committed = false;
    while (left) {
        Frame f = next();
        const Str op = f.get();
        if (op == L"progress") {
            // A completed undo or disposal is rechecked against the live object.
        } else if (committed) {
            require(false, 91);
        } else if (op == L"directory") {
            auto dir = f.get();
            require(allowed.count(dir), 91);
            pins.created.emplace_back(dir, f.get());
        } else if (op == L"add") {
            auto path = f.get();
            require(staged.count(path), 91);
            added.push_back({path, staged.at(path), f.get(), f.get()});
        } else if (op == L"publish") {
            auto path = f.get();
            require(destinations.count(path), 91);
            published.insert(path);
        } else if (op == L"retire") {
            auto path = f.get(), dest = f.get();
            require(destinations.count(path) && destinations.at(path) == dest, 91);
            moved.push_back({path, dest, f.get(), f.get()});
        } else if (op == L"expect") {
            auto name = f.get();
            if (reg.expected.count(name)) reg.previous[name] = reg.expected.at(name);
            reg.expected[name] = f.value();
        } else if (op == L"unregister") {
            require(reg.removing && reg.hadEntry, 91);
            reg.deleted = true;
        } else if (op == L"commit") {
            committed = true;
        } else require(false, 91);
        require(f.done(), 91);
    }

    subject = root;
    const bool exists = pins.pin(root, false);
    if (exists) require(identity(pins.pins.at(root), root, true) == id, 91);
    else require(!committed && !reg.hadEntry && moved.empty(), 91);
    for (const auto& [path, expected] : pins.created) {
        if (pins.pin(path, false))
            require(identity(pins.pins.at(path), path, true) == expected, 91);
    }
    auto present = [&](const Str& path) { return pins.pin(parent(path), false) && !missing(path); };
    auto matches = [](const Handle& h, const Str& path, const Entry& item) {
        return identity(h, path) == item.id && digest(h) == item.hash;
    };
    auto progress = [&]() {
        event({L"progress"});
        interruptAt("recovery");
    };

    // A previous recovery may already have restored an original. Verify both
    // names before deciding that the absence of a backup means success.
    if (committed) {
        reg.verify();
        for (const auto& item : added) {
            subject = item.dest;
            require(present(item.dest) && matches(inspect(item.dest, false), item.dest, item), 91);
        }
    } else {
        for (auto it = added.rbegin(); it != added.rend(); ++it) {
            const Str& path = it->path != it->dest && published.count(it->dest) && !present(it->path)
                ? it->dest : it->path;
            subject = path;
            if (!present(path)) continue;
            auto h = inspect(path, true);
            if (!matches(h, path, *it)) {
                auto previous = std::find_if(moved.begin(), moved.end(), [&](const Entry& item) {
                    return item.path == path && matches(h, path, item);
                });
                require(previous != moved.end() && !present(previous->dest), 91);
                continue;
            }
            dispose(h);
            progress();
        }
    }
    for (auto it = moved.rbegin(); it != moved.rend(); ++it) {
        subject = it->path + L" (original: " + it->dest + L")";
        if (!present(it->dest)) {
            require(committed || (present(it->path) && matches(inspect(it->path, false), it->path, *it)), 91);
            continue;
        }
        auto h = inspect(it->dest, true);
        require(matches(h, it->dest, *it), 91);
        if (committed) dispose(h);
        else {
            require(!present(it->path), 91);
            relocate(h, it->path);
            require(matches(h, it->path, *it), 91);
        }
        progress();
    }
    subject = reg.entry;
    if (!committed) reg.restore(suffix, [] { journal.event({L"progress"}); interruptAt("registry-recovery"); });
    for (auto it = pins.created.rbegin(); it != pins.created.rend(); ++it) {
        const auto& [path, expected] = *it;
        if ((committed && path != backup && path.find(backup + L"\\") != 0) || missing(path)) continue;
        subject = path;
        pins.pins.erase(path);
        Handle h(CreateFileW(path.c_str(), FILE_READ_ATTRIBUTES | DELETE, 0, nullptr, OPEN_EXISTING,
            FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT, nullptr));
        require(h.valid() && identity(h, path, true) == expected, 91);
        dispose(h);
    }
    finish();
}
