"""Process-lifetime ownership guard for the single MS01 USB camera."""
import os


class CameraSession:
    def __init__(self,name='Local\\MS01-IR-1D6B-0102'):
        self.name=name;self.handle=None;self.owned=False

    def acquire(self):
        if self.owned:return True
        if os.name!='nt':self.owned=True;return True
        import ctypes
        from ctypes import wintypes
        self.api=ctypes.WinDLL('kernel32',use_last_error=True)
        self.api.CreateMutexW.argtypes=[wintypes.LPVOID,wintypes.BOOL,wintypes.LPCWSTR]
        self.api.CreateMutexW.restype=wintypes.HANDLE
        self.api.WaitForSingleObject.argtypes=[wintypes.HANDLE,wintypes.DWORD]
        self.api.WaitForSingleObject.restype=wintypes.DWORD
        self.api.ReleaseMutex.argtypes=[wintypes.HANDLE]
        self.api.CloseHandle.argtypes=[wintypes.HANDLE]
        self.handle=self.api.CreateMutexW(None,False,self.name)
        if not self.handle:raise ctypes.WinError(ctypes.get_last_error())
        result=self.api.WaitForSingleObject(self.handle,0)
        if result in (0,0x80):self.owned=True;return True
        self.api.CloseHandle(self.handle);self.handle=None
        if result==0x102:return False
        raise ctypes.WinError(ctypes.get_last_error())

    def close(self):
        if self.handle:
            if self.owned:self.api.ReleaseMutex(self.handle)
            self.api.CloseHandle(self.handle)
        self.handle=None;self.owned=False
