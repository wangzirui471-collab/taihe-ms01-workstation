"""Read the MS01 sensor temperature register directly through the vendor SDK.

The header (shipped as ms01_sdk.lib) documents ms01_open/ms01_read_reg16/ms01_close.
AF0130 exposes its temperature in TEMP_DATA_CTRL (0x33C8); this driver returns the
two bytes swapped, so 0x1700 means 0x17 = 23. No vendor calibration curve is
applied - the value is the sensor's own integer reading.
"""
import ctypes
import json
import sys
from pathlib import Path

DLL_DIR = Path(__file__).resolve().parent.parent / 'windows_capture'


def read():
    dll = ctypes.WinDLL(str(DLL_DIR / 'th_driver_lib.dll'))
    dll.ms01_open.restype = ctypes.c_int
    dll.ms01_read_reg16.argtypes = [ctypes.c_uint16, ctypes.POINTER(ctypes.c_uint16)]
    dll.ms01_read_reg16.restype = ctypes.c_int
    dll.ms01_close.restype = None
    if dll.ms01_open() != 0:
        return {'ok': False, 'reason': 'device_not_open'}
    try:
        value = ctypes.c_uint16(0)
        if dll.ms01_read_reg16(0x33C8, ctypes.byref(value)) != 0:
            return {'ok': False, 'reason': 'register_read_failed'}
        raw = value.value
        swapped = ((raw & 0xFF) << 8) | ((raw >> 8) & 0xFF)
        return {'ok': True, 'register': '0x33C8', 'raw': raw,
                'celsius': swapped & 0xFF, 'source': 'AF0130 TEMP_DATA_CTRL (byte-swapped)'}
    finally:
        dll.ms01_close()


if __name__ == '__main__':
    print(json.dumps(read(), ensure_ascii=False))
