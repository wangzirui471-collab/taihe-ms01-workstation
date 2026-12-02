"""Optional AMD/Intel/NVIDIA DirectML dependency archive; official wheel hash."""
import os
from pathlib import Path
import hashlib,json,shutil,urllib.request,zipfile
build=Path(os.environ.get('MS01_BUILD','D:/ms01-workstation-build'));out=Path(os.environ.get('MS01_OUT','D:/MS01_Workstation_20261029'))
version='1.24.4'
with urllib.request.urlopen(f'https://pypi.org/pypi/onnxruntime-directml/{version}/json',timeout=20) as response:data=json.load(response)
item=next(v for v in data['urls'] if v['filename'].endswith('cp313-cp313-win_amd64.whl'))
wheel=build/'wheels'/item['filename']
if not wheel.exists():
    with urllib.request.urlopen(item['url'],timeout=30) as response,wheel.open('wb') as target:shutil.copyfileobj(response,target,1024*1024)
with wheel.open('rb') as f:digest=hashlib.file_digest(f,'sha256').hexdigest()
assert digest==item['digests']['sha256']
extract=build/'directml';extract.mkdir(exist_ok=True)
target=out/'MS01_GPU_Runtime_DirectML.zip'
with zipfile.ZipFile(wheel) as source,zipfile.ZipFile(target,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=1) as archive:
    for entry in source.infolist():
        if entry.is_dir():continue
        with source.open(entry) as s,archive.open('gpu-deps/'+entry.filename,'w') as t:shutil.copyfileobj(s,t,1024*1024)
    source.extractall(extract/'gpu-deps')
    manifest=dict(package='onnxruntime-directml',version=version,wheel=wheel.name,sha256=digest,hardware_test='PENDING')
    archive.writestr('gpu-deps/runtime_manifest.json',json.dumps(manifest))
(out/'directml_runtime_build.json').write_text(json.dumps(manifest,indent=2))
print(str(target),flush=True)
