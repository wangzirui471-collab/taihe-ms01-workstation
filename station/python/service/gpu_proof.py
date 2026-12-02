"""Startup proof that every neural model executed kernels on the chosen GPU."""
import json, shutil, subprocess, time
from pathlib import Path
import numpy as np


def profile_counts(events):
    counts={}
    for event in events:
        provider=event.get('args',{}).get('provider')
        if event.get('cat')=='Node' and provider:
            counts[provider]=counts.get(provider,0)+1
    return counts


def prove_session(session, provider):
    if session.get_providers()[0]!=provider:
        raise RuntimeError('Requested GPU provider did not initialize')
    feeds={}
    for value in session.get_inputs():
        if value.type!='tensor(float)':
            raise RuntimeError('Unsupported model warmup input: '+value.type)
        shape=[v if isinstance(v,int) and v>0 else 1 for v in value.shape]
        feeds[value.name]=np.zeros(shape,dtype='float32')
    started=time.perf_counter()
    try:outputs=session.run(None,feeds)
    except Exception as error:
        if provider=='CPUExecutionProvider':raise
        from gpu_runtime import GpuInitializationError
        raise GpuInitializationError('GPU warmup execution failed: '+str(error)) from error
    if not all(np.isfinite(v).all() for v in outputs):
        raise RuntimeError('Model warmup returned non-finite values')
    elapsed=round((time.perf_counter()-started)*1000,1)
    # end_profiling() returns '' when profiling was not enabled; Path('')
    # resolves to '.', whose read_text() fails with a misleading
    # PermissionError. Treat a missing/empty profile as "unproven" instead.
    result=session.end_profiling()
    counts={};profile_path=None
    if result:
        profile=Path(result)
        if profile.is_file():
            profile_path=str(profile)
            try:counts=profile_counts(json.loads(profile.read_text(encoding='utf-8')))
            except (OSError,ValueError):counts={}
    if provider!='CPUExecutionProvider' and counts.get(provider,0)==0:
        from gpu_runtime import GpuInitializationError
        raise GpuInitializationError('No verified '+provider+' kernel events (profile='+(profile_path or 'unavailable')+')')
    verified=provider=='CPUExecutionProvider' or counts.get(provider,0)>0
    return dict(provider=provider,kernel_events=counts,warmup_ms=elapsed,profile=profile_path,verified=verified)


def nvidia_devices():
    executable=shutil.which('nvidia-smi')
    if not executable:
        return []
    try:
        options=dict(capture_output=True,text=True,timeout=8)
        if hasattr(subprocess,'CREATE_NO_WINDOW'):
            options['creationflags']=subprocess.CREATE_NO_WINDOW
        result=subprocess.run([executable,'--query-gpu=name,driver_version,memory.total',
                               '--format=csv,noheader,nounits'],**options)
        return result.stdout.strip().splitlines() if result.returncode==0 else []
    except (OSError,subprocess.TimeoutExpired):
        return []


def prove_engine(engine, provider, output):
    models={}
    body=engine.yolo_body
    if body is None:
        # Default build: body is MediaPipe on CPU, so only ONNX hand models are
        # proven on the selected provider. Saying otherwise would be false.
        body_stage='Body33 MediaPipe CPU (旧版设置); Hand21 ONNX on '+provider
    elif hasattr(body,'det'):
        models.update(body_detector=body.det.session,body_pose=body.pose.session)
        body_stage='ONNX body on '+provider
    else:
        models['body_pose']=body.session
        body_stage='ONNX body on '+provider
    models.update(hand_detector=engine.hand21_backend.det.session,
                  hand_pose=engine.hand21_backend.pose.session)
    report=dict(provider=provider,models={},gpu_devices=nvidia_devices(),body_stage=body_stage,
                scope='Executed startup model kernels; not an FPS or accuracy benchmark')
    for name,session in models.items():
        report['models'][name]=prove_session(session,provider)
    report['all_models_used_selected_provider']=all(
        item.get('verified') for item in report['models'].values())
    Path(output).write_text(json.dumps(report,indent=2),encoding='utf-8')
    return report


def app_model_key(provider, app_dir):
    """Fingerprint of everything the proof depends on: provider + model files."""
    import hashlib
    from pathlib import Path as _P
    h = hashlib.sha256(provider.encode())
    try:
        for f in sorted(_P(app_dir).glob('*.onnx')):
            st = f.stat()
            h.update(f'{f.name}:{st.st_size}:{int(st.st_mtime)}'.encode())
    except OSError:
        return None
    return h.hexdigest()[:20]


def cached_proof(engine, provider, output, app_dir, ttl_seconds=43200):
    """Reuse the last successful proof when nothing it measured has changed.

    prove_session runs real kernels on every model, which costs about three
    seconds at every connect — long enough that operators notice. The result only
    depends on the provider and the model bytes, so a matching, recent report is
    just as valid, and a changed model or provider misses the cache.
    """
    import json, time
    from pathlib import Path as _P
    key = app_model_key(provider, app_dir)
    cache = _P(output).with_name('gpu_startup_cache.json')
    if key:
        try:
            data = json.loads(cache.read_text(encoding='utf-8'))
            age = time.time() - float(data.get('cached_at', 0))
            if data.get('key') == key and 0 <= age <= ttl_seconds:
                report = dict(data['report'])
                report['cached'] = True
                report['cache_age_s'] = round(age, 1)
                return report
        except (OSError, ValueError, KeyError, TypeError):
            pass
    report = prove_engine(engine, provider, output)
    if key:
        try:
            cache.write_text(json.dumps({'key': key, 'cached_at': time.time(),
                                         'report': report}, ensure_ascii=False), encoding='utf-8')
        except OSError:
            pass
    return report
