"""Bounded frame format used by the temporary Linux preview."""
from dataclasses import dataclass
import struct
import numpy as np

HEADER = struct.Struct("<4sIIIIQQQ")
PLANES = struct.Struct('<IIIIdQ')


@dataclass(frozen=True)
class Frame:
    sequence: int
    timestamp: int
    captured_ns: int
    ir: np.ndarray
    depth: np.ndarray | None = None
    confidence: np.ndarray | None = None
    depth_scale_m: float | None = None
    depth_aligned: bool = False


def decode_frame(blob):
    if len(blob) < HEADER.size:
        raise ValueError("Truncated frame header")
    magic, version, width, height, size, sequence, timestamp, captured_ns = HEADER.unpack_from(blob)
    if magic != b"MSIR" or version not in (1,2):
        raise ValueError("Unsupported frame format")
    if not 1 <= width <= 4096 or not 1 <= height <= 4096:
        raise ValueError("Invalid image dimensions")
    if len(blob) != HEADER.size + size:
        raise ValueError("Inconsistent frame payload")
    pixels=width*height
    if version==1:
        if size!=pixels*2:raise ValueError('Inconsistent IR payload')
        return Frame(sequence,timestamp,captured_ns,
                     np.frombuffer(blob,dtype='<u2',offset=HEADER.size).reshape(height,width))
    if size<PLANES.size:raise ValueError('Truncated plane descriptor')
    ir_bytes,depth_bytes,conf_bytes,flags,scale,reserved=PLANES.unpack_from(blob,HEADER.size)
    if (ir_bytes!=pixels*2 or depth_bytes not in (0,pixels*2) or conf_bytes not in (0,pixels*4)
            or size!=PLANES.size+ir_bytes+depth_bytes+conf_bytes or flags&~1 or reserved
            or not np.isfinite(scale) or scale<0):
        raise ValueError('Invalid SDK plane layout or depth scale')
    offset=HEADER.size+PLANES.size
    ir=np.frombuffer(blob,dtype='<u2',offset=offset,count=pixels).reshape(height,width);offset+=ir_bytes
    depth=np.frombuffer(blob,dtype='<u2',offset=offset,count=pixels).reshape(height,width) if depth_bytes else None
    offset+=depth_bytes
    confidence=np.frombuffer(blob,dtype='<f4',offset=offset,count=pixels).reshape(height,width) if conf_bytes else None
    return Frame(sequence,timestamp,captured_ns,ir,depth,confidence,scale or None,bool(flags&1))
