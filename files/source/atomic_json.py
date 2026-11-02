"""Best-effort telemetry publishing; a Windows reader must not stop capture."""
import json
import os
from pathlib import Path
import time


def publish_json(path,data):
    path=Path(path)
    temporary=path.with_name(f'{path.name}.{os.getpid()}.tmp')
    try:
        temporary.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')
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
