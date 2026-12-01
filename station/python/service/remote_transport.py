"""One authenticated, lossless SDK-frame request to the GPU service."""
import json,time,urllib.request,urllib.error
from live_frames import decode_frame
from protocol import encode_packet,validate_result

def request_inference(url,token,blob,sid,rotation):
    frame=decode_frame(blob)
    req=urllib.request.Request(url+'/infer',data=encode_packet(blob),headers={
        'Authorization':'Bearer '+token,'X-MS01-Session':sid,'X-MS01-Rotation':str(rotation),
        'Content-Type':'application/octet-stream'})
    tick=time.monotonic()
    # Avoid an environment-configured Internet proxy for private camera traffic.
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req,timeout=2) as response:
            payload=response.read(2_000_001)
            if len(payload)>2_000_000:raise ValueError('Oversized inference response')
            result=json.loads(payload,parse_constant=lambda value:(_ for _ in ()).throw(ValueError('Non-finite JSON')))
    except urllib.error.HTTPError as error:
        try:message=json.loads(error.read(2000)).get('error',str(error))
        except (ValueError,AttributeError):message=str(error)
        raise RuntimeError('GPU service '+str(error.code)+': '+str(message)[:240]) from error
    validate_result(result,sid,frame.sequence,sdk_timestamp=frame.timestamp)
    return result,frame,(time.monotonic()-tick)*1000

