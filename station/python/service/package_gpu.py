"""Verify official PyPI wheel hashes and merge an optional CUDA runtime ZIP."""
import os
from pathlib import Path
import hashlib,json,urllib.request,zipfile,shutil
WHEELS=Path(os.environ.get('MS01_BUILD','D:/ms01-workstation-build'))/'wheels'
OUT=Path(os.environ.get('MS01_OUT','D:/MS01_Workstation_20261029'));OUT.mkdir(parents=True,exist_ok=True)
packages=[('onnxruntime-gpu','1.23.2'),('nvidia-cuda-runtime-cu12','12.8.90'),('nvidia-cublas-cu12','12.8.4.1'),('nvidia-cudnn-cu12','9.10.2.21')]
manifest=[]
for name,version in packages:
    with urllib.request.urlopen(f'https://pypi.org/pypi/{name}/{version}/json',timeout=30) as response:data=json.load(response)
    candidates=[p for p in WHEELS.glob('*.whl') if p.name.startswith(name.replace('-','_')+'-'+version+'-')]
    if len(candidates)!=1:raise ValueError('Missing or ambiguous wheel: '+name)
    p=candidates[0];expected=next(f['digests']['sha256'] for f in data['urls'] if f['filename']==p.name)
    actual=hashlib.file_digest(p.open('rb'),'sha256').hexdigest()
    if expected!=actual:raise ValueError('PyPI hash mismatch: '+p.name)
    manifest.append(dict(package=name,version=version,wheel=p.name,sha256=actual))
target=OUT/'MS01_GPU_Runtime_CUDA12.zip'
with zipfile.ZipFile(target,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=1,allowZip64=True) as archive:
    paths=set()
    for item in manifest:
        with zipfile.ZipFile(WHEELS/item['wheel']) as wheel:
            for entry in wheel.infolist():
                if entry.is_dir():continue
                relative=entry.filename
                if relative.startswith('/') or '..' in Path(relative).parts:raise ValueError('Invalid wheel entry')
                destination='gpu-deps/'+relative
                if destination in paths:continue
                paths.add(destination)
                with wheel.open(entry) as source,archive.open(destination,'w',force_zip64=True) as output:shutil.copyfileobj(source,output,1024*1024)
    archive.writestr('gpu-deps/runtime_manifest.json',json.dumps(manifest,indent=2))
(OUT/'gpu_runtime_build.json').write_text(json.dumps(dict(packages=manifest,bytes=target.stat().st_size,sha256=hashlib.file_digest(target.open('rb'),'sha256').hexdigest(),hardware_test='NOT_RUN'),indent=2))
print(target,flush=True)
