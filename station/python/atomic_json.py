"""Best-effort telemetry publishing; a Windows reader must not stop capture."""
import json
import os
from pathlib import Path
import time


def publish_json(path,data,compact=False):
    path=Path(path)
    temporary=path.with_name(f'{path.name}.{os.getpid()}.tmp')
    try:
        # compact 用于逐帧发布的低延迟通道：不缩进、不留空格，
        # 4 KB 的帧比缩进版小一半以上，读端 json.load 也更快。
        text=(json.dumps(data,ensure_ascii=False,separators=(',',':')) if compact
              else json.dumps(data,ensure_ascii=False,indent=2))
        temporary.write_text(text,encoding='utf-8')
        for attempt in range(5):
            try:
                temporary.replace(path)
                return True
            except PermissionError:
                if attempt<4:time.sleep(.002)
        return False
    except OSError:
        return False
    finally:
        try:temporary.unlink(missing_ok=True)
        except OSError:pass
