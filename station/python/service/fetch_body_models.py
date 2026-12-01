"""Official OpenMMLab ONNX models for an evaluated GPU body path."""
from pathlib import Path
import hashlib,json,urllib.request,zipfile
ROOT=Path(__file__).resolve().parents[1]
target=ROOT/'body-gpu-models';target.mkdir(exist_ok=True)
models={
 'person':('https://download.openmmlab.com/mmpose/v1/projects/rtmposev1/onnx_sdk/yolox_m_8xb8-300e_humanart-c2c7a14a.zip',(640,640)),
 'wholebody':('https://download.openmmlab.com/mmpose/v1/projects/rtmw/onnx_sdk/rtmw-dw-x-l_simcc-cocktail14_270e-384x288_20231122.zip',(288,384)),
}
manifest=[]
for name,(url,size) in models.items():
 folder=target/name;folder.mkdir(exist_ok=True);archive=target/(name+'.zip')
 if not archive.exists():
  with urllib.request.urlopen(url,timeout=40) as response,archive.open('wb') as output:
   while True:
    chunk=response.read(1024*1024)
    if not chunk:break
    output.write(chunk)
 with zipfile.ZipFile(archive) as source:
  names=[v for v in source.namelist() if v.endswith('.onnx')]
  if len(names)!=1:raise ValueError('Expected one ONNX model in official archive')
  with source.open(names[0]) as inp,(folder/'model.onnx').open('wb') as out:
   import shutil;shutil.copyfileobj(inp,out,1024*1024)
 digest=hashlib.sha256((folder/'model.onnx').read_bytes()).hexdigest()
 manifest.append(dict(name=name,url=url,sha256=digest,input_size=size,license='OpenMMLab Apache-2.0 code; upstream model/dataset terms retained'))
 print(name,folder/'model.onnx',flush=True)
(target/'sources.json').write_text(json.dumps(manifest,indent=2))
