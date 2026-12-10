"""Windows Job Object ownership for suspended worker children and their descendants."""
import ctypes
import time


class WindowsProcessTree:
    """Assign the suspended root before it can create child processes."""

    def __init__(self, process):
        from ctypes import wintypes as w

        class BasicLimits(ctypes.Structure):
            _fields_ = [("processTime", ctypes.c_int64), ("jobTime", ctypes.c_int64),
                        ("flags", w.DWORD), ("minimum", ctypes.c_size_t), ("maximum", ctypes.c_size_t),
                        ("processLimit", w.DWORD), ("affinity", ctypes.c_size_t),
                        ("priority", w.DWORD), ("scheduling", w.DWORD)]

        class Limits(ctypes.Structure):
            _fields_ = [("basic", BasicLimits), ("io", ctypes.c_uint64 * 6), ("memory", ctypes.c_size_t * 4)]

        class ThreadEntry(ctypes.Structure):
            _fields_ = [(name, w.DWORD) for name in ("size", "usage", "thread", "owner", "priority", "delta", "flags")]

        self.api = ctypes.WinDLL("kernel32", use_last_error=True)
        methods = {
            "CreateJobObjectW": (w.HANDLE, [w.LPVOID, w.LPCWSTR]),
            "SetInformationJobObject": (w.BOOL, [w.HANDLE, ctypes.c_int, w.LPVOID, w.DWORD]),
            "QueryInformationJobObject": (w.BOOL, [w.HANDLE, ctypes.c_int, w.LPVOID, w.DWORD, w.LPVOID]),
            "AssignProcessToJobObject": (w.BOOL, [w.HANDLE, w.HANDLE]),
            "TerminateJobObject": (w.BOOL, [w.HANDLE, w.UINT]),
            "CreateToolhelp32Snapshot": (w.HANDLE, [w.DWORD, w.DWORD]),
            "Thread32First": (w.BOOL, [w.HANDLE, ctypes.POINTER(ThreadEntry)]),
            "Thread32Next": (w.BOOL, [w.HANDLE, ctypes.POINTER(ThreadEntry)]),
            "OpenThread": (w.HANDLE, [w.DWORD, w.BOOL, w.DWORD]),
            "ResumeThread": (w.DWORD, [w.HANDLE]),
            "CloseHandle": (w.BOOL, [w.HANDLE]),
        }
        for name, (result, arguments) in methods.items():
            function = getattr(self.api, name)
            function.argtypes, function.restype = arguments, result
        self.handle = self.api.CreateJobObjectW(None, None)
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            limits = Limits()
            limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if not self.api.SetInformationJobObject(self.handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
                raise ctypes.WinError(ctypes.get_last_error())
            if not self.api.AssignProcessToJobObject(self.handle, int(process._handle)):
                raise ctypes.WinError(ctypes.get_last_error())
            snapshot = self.api.CreateToolhelp32Snapshot(4, 0)
            if snapshot == ctypes.c_void_p(-1).value:
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                entry = ThreadEntry()
                entry.size = ctypes.sizeof(entry)
                present = self.api.Thread32First(snapshot, ctypes.byref(entry))
                while present and entry.owner != process.pid:
                    present = self.api.Thread32Next(snapshot, ctypes.byref(entry))
                if not present:
                    raise OSError("找不到已挂起的代理线程。")
                thread = self.api.OpenThread(2, False, entry.thread)
                if not thread:
                    raise ctypes.WinError(ctypes.get_last_error())
                try:
                    if self.api.ResumeThread(thread) != 1:
                        raise OSError("代理线程挂起状态异常。")
                finally:
                    self.api.CloseHandle(thread)
            finally:
                self.api.CloseHandle(snapshot)
        except BaseException:
            self.close()
            raise

    def finish(self):
        if not self.api.TerminateJobObject(self.handle, 1):
            raise ctypes.WinError(ctypes.get_last_error())
        # JOBOBJECT_BASIC_ACCOUNTING_INFORMATION ends with four DWORD counters.
        info = (ctypes.c_uint32 * 12)()
        deadline = time.monotonic() + 10
        while True:
            if not self.api.QueryInformationJobObject(self.handle, 1, ctypes.byref(info), ctypes.sizeof(info), None):
                raise ctypes.WinError(ctypes.get_last_error())
            if info[10] == 0:  # ActiveProcesses
                return
            if time.monotonic() >= deadline:
                raise OSError("未能确认代理子进程已全部退出。")
            time.sleep(0.05)

    def close(self):
        self.api.CloseHandle(self.handle)
