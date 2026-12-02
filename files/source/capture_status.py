"""根据 SDK 日志区分无设备、视频流失败和配置错误。"""
import re


def capture_failure(code,log=''):
    lower=log.lower()
    codes=re.findall(r'get stream ctrl failed:\s*(-?\d+)',lower)
    if code==3 and codes:
        return dict(reason='stream_negotiation_failed',
                    message=f'SDK 视频流协商失败（{codes[-1]}）。',
                    action='确认相机型号与厂商 SDK 版本，检查 USB 连接。')
    if code==2:
        return dict(reason='invalid_arguments',message='采集程序不支持当前启动参数（代码 2）。',
                    action='使用匹配的采集程序和感知台运行包。')
    if code==3 and ('[ms01] device not found' in lower or '[product] device not found' in lower):
        return dict(reason='device_not_found',
                    message='MS01 USB device not found (1D6B:0102).',
                    action='Reconnect MS01 USB data cable and power, then restart.')
    if code==3:
        return dict(reason='initialization_failed',message='MS01 camera initialization failed (code 3).',
                    action='Check its USB connection, SDK driver and other camera programs.')
    if code==4:
        return dict(reason='stream_failed',message='MS01 could not start its IR stream (code 4).',
                    action='Close other MS01 programs, check USB cable, then restart.')
    if code==5:
        return dict(reason='frame_write_failed',message='MS01 could not write IR frames (code 5).',
                    action='Extract the complete package to a writable folder, then restart.')
    return dict(reason='capture_exited',message=f'MS01 capture exited (code {code}).',
                action='See outputs/hand_face_viewer/native_capture.log for details.')
