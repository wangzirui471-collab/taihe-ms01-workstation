"""Versioned, bounded transport of the existing same-frame SDK packet."""
import hmac,ipaddress,json,math,re,zlib
from urllib.parse import urlsplit
from live_frames import decode_frame
MAX_PACKET=4_000_000
MAX_WIRE=4_100_000

def encode_packet(packet):
    if len(packet)>MAX_PACKET:raise ValueError('SDK packet too large')
    return zlib.compress(packet,1)

def decode_packet(payload):
    if not 1<=len(payload)<=MAX_WIRE:raise ValueError('Invalid packet size')
    decoder=zlib.decompressobj()
    try:packet=decoder.decompress(payload,MAX_PACKET+1)
    except zlib.error as e:raise ValueError('Invalid compressed packet') from e
    if len(packet)>MAX_PACKET or not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
        raise ValueError('Truncated, oversized or trailing packet')
    frame=decode_frame(packet)
    if frame.ir.shape!=(480,640):raise ValueError('Expected MS01 640x480')
    return packet

def authorized(header,token):
    return len(token)>=24 and token.isascii() and (header or '').isascii() and hmac.compare_digest(header or '', 'Bearer '+token)

def session_id(value):
    if not re.fullmatch('[a-f0-9]{32}',value or ''):raise ValueError('Invalid session ID')
    return value

def normalize_url(value):
    value=value.strip().rstrip('/');p=urlsplit(value)
    if p.scheme not in ('http','https') or p.username or p.password or p.path or p.query or p.fragment:
        raise ValueError('GPU address must be a LAN HTTP(S) origin')
    host=p.hostname
    if not host:raise ValueError('GPU address needs a host')
    if host!='localhost':
        try:ip=ipaddress.ip_address(host)
        except ValueError:raise ValueError('Use a numeric LAN IP or localhost')
        if not(ip.is_private or ip.is_loopback) or ip.is_unspecified or ip.is_multicast:
            raise ValueError('Only LAN/loopback GPU servers are supported')
    try:port=p.port
    except ValueError:raise ValueError('Invalid GPU port')
    if port is not None and not 1<=port<=65535:raise ValueError('Invalid GPU port')
    return value

def validate_result(data,session,sequence,sdk_timestamp=None):
    if not isinstance(data,dict) or (data.get('protocol'),data.get('session'),data.get('sequence'))!=(1,session,sequence):
        raise ValueError('Mismatched result session or sequence')
    if sdk_timestamp is not None:
        if data.get('sdk_timestamp')!=sdk_timestamp:raise ValueError('Mismatched SDK timestamp')
        if not isinstance(data.get('provider'),str) or len(data['provider'])>100:raise ValueError('Invalid provider info')
        model_ms=data.get('model_ms')
        if not isinstance(model_ms,(int,float)) or not math.isfinite(model_ms) or model_ms<0:raise ValueError('Invalid model duration')
    def matrix(value,rows,cols):
        return (isinstance(value,list) and len(value)==rows and all(isinstance(row,list) and len(row)==cols
            and all(isinstance(x,(int,float)) and not isinstance(x,bool) and math.isfinite(x) for x in row) for row in value))
    people,details=data.get('people'),data.get('details')
    if not isinstance(people,list) or len(people)>8 or not isinstance(details,list) or len(details)>16:
        raise ValueError('Invalid people/hand count')
    ids=set()
    for person in people:
        pid=person.get('id')
        if type(pid) is not int or pid<=0 or pid in ids or not matrix(person.get('pose33'),33,4):raise ValueError('Invalid body')
        ids.add(pid)
    for hand in details:
        if hand.get('kind')!='hand' or not matrix(hand.get('points'),21,3):raise ValueError('Invalid hand')
        scores=hand.get('point_scores',[])
        if len(scores)!=21 or any(not isinstance(x,(int,float)) or not math.isfinite(x) or not 0<=x<=1 for x in scores):
            raise ValueError('Invalid hand scores')
        if hand.get('person_id') is not None and hand['person_id'] not in ids:raise ValueError('Invalid hand owner')
    return data

def json_bytes(value):return json.dumps(value,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode('utf-8')
