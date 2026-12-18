// Included inside installer-guard.cpp. Keep the original value type and bytes.
// The empty name represents only the default value of the remembered location.
// The same comparisons run against the isolated registration fixture.
struct RegistryBackup {
    struct Value {
        DWORD type;
        std::vector<BYTE> bytes;
        bool operator==(const Value& rhs) const { return type == rhs.type && bytes == rhs.bytes; }
        static Value text(const Str& s) {
            auto data = reinterpret_cast<const BYTE*>(s.c_str());
            return {REG_SZ, {data, data + (s.size() + 1) * sizeof(wchar_t)}};
        }
        Str string() const {
            require(type == REG_SZ && bytes.size() >= sizeof(wchar_t), 88);
            Str s(bytes.size() / sizeof(wchar_t), L'\0');
            std::memcpy(s.data(), bytes.data(), bytes.size());
            s.pop_back();
            return s;
        }
    };
    struct Key {
        HKEY h = nullptr;
        ~Key() { if (h) RegCloseKey(h); }
    };
    using Values = std::map<Str, Value>;
    Str ini, entry, location, vendor, installRoot;
    Values original, expected, previous;
    bool captured = false, removing = false, deleted = false;
    bool hadLocation = false, hadVendor = false, hadEntry = false;

    static bool open(Key& key, const Str& path) {
        auto result = RegOpenKeyExW(HKEY_CURRENT_USER, path.c_str(), 0, KEY_READ | KEY_WOW64_64KEY, &key.h);
        require(result == ERROR_SUCCESS || result == ERROR_FILE_NOT_FOUND, 88);
        return result == ERROR_SUCCESS;
    }

    // Query the default value in isolation. Never snapshot or replay other vendor data.
    bool read(const Str& path, Values& values) const {
        const bool remembered = path == location;
        if (!ini.empty()) {
            std::vector<wchar_t> section(65536);
            auto length = GetPrivateProfileSectionW(path.c_str(), section.data(),
                static_cast<DWORD>(section.size()), ini.c_str());
            require(length < section.size() - 2, 88);
            for (auto p = section.data(); *p; p += wcslen(p) + 1) {
                Str line(p);
                auto split = line.find(L'=');
                require(split != Str::npos && split > 0, 88);
                Str name = line.substr(0, split);
                if (remembered && name != L"Default") continue;
                values.emplace(remembered ? L"" : name, Value::text(line.substr(split + 1)));
            }
            return length != 0;
        }
        Key key;
        if (!open(key, path)) return false;
        DWORD count = 1, children = 0;
        if (!remembered) {
            require(RegQueryInfoKeyW(key.h, nullptr, nullptr, nullptr, &children, nullptr, nullptr,
                &count, nullptr, nullptr, nullptr, nullptr) == ERROR_SUCCESS && children == 0, 88);
        }
        for (DWORD i = 0; i < count; ++i) {
            wchar_t name[128]{};
            DWORD n = 128, size = 0, type = 0;
            if (!remembered) {
                require(RegEnumValueW(key.h, i, name, &n, nullptr, nullptr, nullptr, nullptr)
                    == ERROR_SUCCESS && n != 0, 88);
            }
            auto result = RegQueryValueExW(key.h, name, nullptr, &type, nullptr, &size);
            if (remembered && result == ERROR_FILE_NOT_FOUND) break;
            require(result == ERROR_SUCCESS && size <= 65536, 88);
            Value v{type, std::vector<BYTE>(size)};
            require(RegQueryValueExW(key.h, name, nullptr, &v.type, v.bytes.data(), &size) == ERROR_SUCCESS &&
                size == v.bytes.size() && values.emplace(name, std::move(v)).second, 88);
        }
        return true;
    }

    void capture(const Str& fixture, const Str& publisher, const Str& root, bool uninstall) {
        require(!captured && !root.empty(), 88);
        installRoot = root;
        ini = fixture;
        removing = uninstall;
        vendor = L"Software\\" + publisher;
        location = vendor + L"\\" + product;
        entry = Str(L"Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\") + product;
        Key key;
        hadVendor = ini.empty() && open(key, vendor);
        hadLocation = read(location, original);
        hadEntry = read(entry, original);
        expected = original;
        captured = true;
    }

    static bool same(const Values& a, const Values& b, const Str& name) {
        auto l = a.find(name), r = b.find(name);
        return l == a.end() ? r == b.end() : r != b.end() && l->second == r->second;
    }

    void expect(const Str& name, const Str& value) {
        require(captured && !removing && (!name.empty() || value == installRoot), 88);
        Values current;
        read(name.empty() ? location : entry, current);
        require(same(current, expected, name), 88);
        // MokuReceipt changes more than once. A failed write can leave its
        // immediately preceding owned value in place.
        if (expected.count(name)) previous[name] = expected.at(name);
        Value next = Value::text(value);
        if (!ini.empty()) {
            if (name == L"InstallLocation" || name == L"UninstallString")
                next = Value::text(L"'" + value + L"'");
        } else if (name == L"NoModify" || name == L"NoRepair" || name == L"EstimatedSize") {
            wchar_t* end = nullptr;
            const auto parsed = wcstoull(value.c_str(), &end, 10);
            require(!value.empty() && !*end && parsed <= MAXDWORD, 88);
            DWORD number = static_cast<DWORD>(parsed);
            auto data = reinterpret_cast<const BYTE*>(&number);
            next = {REG_DWORD, {data, data + sizeof(number)}};
        }
        expected[name] = std::move(next);
    }

    void markRemoval() {
        require(removing && hadEntry && !deleted, 88);
        verify();
        deleted = true;
    }

    void verify() const {
        require(captured, 88);
        Values current;
        read(location, current);
        const bool exists = read(entry, current);
        if (deleted) {
            require(!exists && same(current, original, L""), 88);
        } else {
            require(current == expected && (!hadEntry || exists), 88);
        }
    }

    void restoreValue(const Str& name, const Value* value, const Values& observed) const {
        const Str& path = name.empty() ? location : entry;
        Values now;
        read(path, now);
        require(same(now, observed, name), 88);
        if (!ini.empty()) {
            require(WritePrivateProfileStringW(path.c_str(), name.empty() ? L"Default" : name.c_str(),
                value ? value->string().c_str() : nullptr, ini.c_str()) != FALSE, 88);
            return;
        }
        Key key;
        require(RegOpenKeyExW(HKEY_CURRENT_USER, path.c_str(), 0,
            KEY_SET_VALUE | KEY_WOW64_64KEY, &key.h) == ERROR_SUCCESS, 88);
        auto status = value ? RegSetValueExW(key.h, name.c_str(), 0, value->type, value->bytes.data(),
            static_cast<DWORD>(value->bytes.size())) : RegDeleteValueW(key.h, name.c_str());
        require(status == ERROR_SUCCESS, 88);
    }

    using AfterWrite = void (*)();

    static bool marked(HKEY key, const Str& marker) {
        DWORD type = 0, size = 0;
        auto result = RegQueryValueExW(key, marker.c_str(), nullptr, &type, nullptr, &size);
        if (result == ERROR_FILE_NOT_FOUND) return false;
        require(result == ERROR_SUCCESS && type == REG_NONE && !size, 88);
        return true;
    }

    // Preserve proof of ownership across the gap between undoing the last
    // value and deleting its newly created key. Never claim an empty key just
    // because it did not exist at capture time.
    static void markCleanup(const Str& path, const Str& marker, AfterWrite afterWrite) {
        if (marker.empty()) return;
        Key key;
        require(RegOpenKeyExW(HKEY_CURRENT_USER, path.c_str(), 0,
            KEY_QUERY_VALUE | KEY_SET_VALUE | KEY_WOW64_64KEY, &key.h) == ERROR_SUCCESS, 88);
        if (marked(key.h, marker)) return;
        require(RegSetValueExW(key.h, marker.c_str(), 0, REG_NONE, nullptr, 0) == ERROR_SUCCESS, 88);
        if (afterWrite) afterWrite();
    }

    void removeEmpty(const Str& path, const Str& marker, AfterWrite afterWrite) const {
        if (!ini.empty()) {
            // A truncated section returns size - 2. A two-character buffer
            // would make a populated section indistinguishable from an empty one.
            wchar_t section[4]{};
            if (!GetPrivateProfileSectionW(path.c_str(), section, 4, ini.c_str()))
                require(WritePrivateProfileStringW(path.c_str(), nullptr, nullptr, ini.c_str()) != FALSE, 88);
            return;
        }
        Key key;
        if (!open(key, path)) return;
        if (!marker.empty() && !marked(key.h, marker)) return;
        DWORD children = 0, values = 0;
        require(RegQueryInfoKeyW(key.h, nullptr, nullptr, nullptr, &children, nullptr, nullptr,
            &values, nullptr, nullptr, nullptr, nullptr) == ERROR_SUCCESS, 88);
        if (!children && values == (marker.empty() ? 0u : 1u)) {
            require(RegDeleteKeyExW(HKEY_CURRENT_USER, path.c_str(), KEY_WOW64_64KEY, 0) == ERROR_SUCCESS, 88);
        } else if (!marker.empty()) {
            // A new unrelated value/child must survive. Withdraw only our marker.
            Key edit;
            require(RegOpenKeyExW(HKEY_CURRENT_USER, path.c_str(), 0,
                KEY_QUERY_VALUE | KEY_SET_VALUE | KEY_WOW64_64KEY, &edit.h) == ERROR_SUCCESS &&
                marked(edit.h, marker) && RegDeleteValueW(edit.h, marker.c_str()) == ERROR_SUCCESS, 88);
        } else return;
        if (afterWrite) afterWrite();
    }

    void restore(const Str& operation = {}, AfterWrite afterWrite = nullptr) const {
        if (!captured) return;
        const Str marker = operation.empty() || !ini.empty() ? Str() : L"MokuUndo." + operation;
        Values current;
        read(location, current);
        const bool exists = read(entry, current);
        if (deleted) {
            if (!exists || current != original) {
                require(same(current, original, L""), 88);
                Key fresh;
                if (ini.empty()) {
                    if (!exists) {
                        // The registry class is set atomically at creation, even if the
                        // process dies before writing a single value.
                        Str tag = marker;
                        DWORD disposition = 0;
                        require(RegCreateKeyExW(HKEY_CURRENT_USER, entry.c_str(), 0,
                            tag.empty() ? nullptr : tag.data(), 0, KEY_SET_VALUE | KEY_WOW64_64KEY,
                            nullptr, &fresh.h, &disposition) == ERROR_SUCCESS &&
                            disposition == REG_CREATED_NEW_KEY, 88);
                        if (afterWrite) afterWrite();
                    } else {
                        wchar_t tag[128]{};
                        DWORD length = 128;
                        require(!marker.empty() && RegOpenKeyExW(HKEY_CURRENT_USER, entry.c_str(), 0,
                            KEY_QUERY_VALUE | KEY_SET_VALUE | KEY_WOW64_64KEY, &fresh.h) == ERROR_SUCCESS &&
                            RegQueryInfoKeyW(fresh.h, tag, &length, nullptr, nullptr, nullptr, nullptr,
                                nullptr, nullptr, nullptr, nullptr, nullptr) == ERROR_SUCCESS && tag == marker, 88);
                    }
                } else require(!exists, 88);
                current.erase(L""); // remembered location is not part of the uninstall key
                for (const auto& item : current) require(same(current, original, item.first), 88);
                for (const auto& [name, value] : original) {
                    if (name.empty() || current.count(name)) continue;
                    if (ini.empty()) {
                        // Verify the entire partial entry, then write on the same
                        // handle whose creation or operation tag we checked.
                        Values now;
                        require(read(entry, now) && now == current, 88);
                        require(RegSetValueExW(fresh.h, name.c_str(), 0, value.type, value.bytes.data(),
                            static_cast<DWORD>(value.bytes.size())) == ERROR_SUCCESS, 88);
                    } else restoreValue(name, &value, current);
                    current.emplace(name, value);
                    if (afterWrite) afterWrite();
                }
            }
        } else {
            bool touchedEntry = false, touchedLocation = false;
            for (const auto& [name, value] : expected) {
                if (same(current, original, name)) continue;
                if (!(same(current, expected, name) || (previous.count(name) && same(current, previous, name))))
                    continue; // preserve the competing value; final comparison reports the conflict
                if (name.empty()) {
                    if (!hadVendor) markCleanup(vendor, marker, afterWrite);
                    if (!hadLocation) markCleanup(location, marker, afterWrite);
                } else if (!hadEntry && !touchedEntry) markCleanup(entry, marker, afterWrite);
                restoreValue(name, original.count(name) ? &original.at(name) : nullptr, current);
                if (afterWrite) afterWrite();
                if (name.empty()) touchedLocation = true;
                else touchedEntry = true;
            }
            if (!hadEntry && (touchedEntry || !marker.empty())) removeEmpty(entry, marker, afterWrite);
            if (!hadLocation && (touchedLocation || !marker.empty())) removeEmpty(location, marker, afterWrite);
            if (ini.empty() && !hadVendor && (touchedLocation || !marker.empty())) removeEmpty(vendor, marker, afterWrite);
        }
        Values restored;
        read(location, restored);
        const bool present = read(entry, restored);
        require(present == hadEntry && restored == original, 88);
    }
};
