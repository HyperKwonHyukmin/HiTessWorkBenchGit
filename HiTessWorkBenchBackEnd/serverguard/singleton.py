"""한 번에 하나만 뜨게 하는 이름 있는 뮤텍스(계획 81 D10).

PID 파일은 '검사하고 쓰기' 사이에 두 프로세스가 같이 통과할 수 있다(로그온 때 서버 콘솔과 와치독이 동시에
관리 프로그램을 띄우는 경우). 뮤텍스는 운영체제가 하나만 갖게 하고, 프로세스가 끝나면(급사해도) 저절로 풀린다.

★ WorkBench 저장소의 serverguard/singleton.py 와 같은 내용으로 둔다.
"""
import sys

ERROR_ALREADY_EXISTS = 183
ERROR_ACCESS_DENIED = 5


class NamedMutex:
    """acquire() 가 True 면 이 프로세스가 쥔 것이다. 프로세스가 끝날 때까지 쥐고 있는다(핸들을 닫지 않는다)."""

    def __init__(self, name):
        self.name = name
        self.handle = None

    def acquire(self):
        if sys.platform != "win32":
            return True
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        # Global\ 은 원격 데스크톱의 다른 세션과도 막는다. 만들 권한이 없으면 Local\ 로 물러선다.
        for prefix in ("Global\\", "Local\\"):
            handle = kernel32.CreateMutexW(None, False, prefix + self.name)
            err = ctypes.get_last_error()
            if not handle:
                if err == ERROR_ACCESS_DENIED and prefix.startswith("Global"):
                    continue
                return True     # 뮤텍스를 못 만들면 막지 않는다(PID 파일 검사가 남아 있다)
            if err == ERROR_ALREADY_EXISTS:
                kernel32.CloseHandle(handle)
                return False
            self.handle = handle
            return True
        return True
