"""BGR24 latest-only shared-memory image; aligned 64-bit seqlock."""
import mmap,struct
from pathlib import Path
import numpy as np
HEADER=struct.Struct('<4sIIII4xQQ')

class PreviewWriter:
    def __init__(self,path,width=1280,height=480,allow_narrow=False):
        path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
        self.width=width;self.height=height;self.size=width*height*3;self.version=0;self.allow_narrow=allow_narrow
        self.file=path.open('w+b');self.file.truncate(HEADER.size+self.size)
        self.mem=mmap.mmap(self.file.fileno(),0)
        HEADER.pack_into(self.mem,0,b'MSPV',width,height,3,self.size,0,0)
    def write(self,image,sequence):
        shape_ok=image.shape==(self.height,self.width,3) or (self.allow_narrow and self.width==1280 and image.shape==(self.height,640,3))
        if not shape_ok or image.dtype!=np.uint8:raise ValueError('Preview shape/type mismatch')
        self.version+=2
        struct.pack_into('<Q',self.mem,24,self.version-1)
        struct.pack_into('<IIII',self.mem,4,image.shape[1],image.shape[0],3,image.nbytes)
        self.mem[HEADER.size:HEADER.size+image.nbytes]=np.ascontiguousarray(image).tobytes()
        struct.pack_into('<Q',self.mem,32,int(sequence))
        struct.pack_into('<Q',self.mem,24,self.version)
    def close(self):self.mem.close();self.file.close()
    def __enter__(self):return self
    def __exit__(self,*args):self.close()

def read_preview(path):
    with open(path,'rb') as f,mmap.mmap(f.fileno(),0,access=mmap.ACCESS_READ) as mem:
        magic,w,h,c,size,version,seq=HEADER.unpack_from(mem)
        if magic!=b'MSPV' or version%2 or c!=3 or size!=w*h*c:raise ValueError('Incomplete preview')
        image=np.frombuffer(mem,dtype='uint8',offset=HEADER.size,count=size).copy().reshape(h,w,c)
        if version!=struct.unpack_from('<Q',mem,24)[0]:raise ValueError('Preview changed during read')
        return image,seq
