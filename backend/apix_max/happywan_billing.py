"""Reviewed HappyWan video-reference billing; immutable admission snapshot."""
from decimal import Decimal, InvalidOperation

POLICY='happywan_hundredths_v1'
REFERENCE_TOTAL_VERSION='sdk-d27b658-omni-v3:happywan-70-refs'
EDIT_VERSION='sdk-d27b658-omni-v4:happywan-edit'
EDIT_OUTPUT_CAP_US=45_000_000
REFERENCE_LIMITS={'image':50,'video':10,'audio':10}
REFERENCE_TOTAL_BYTES=96*1024*1024
KEYS=('settlement_policy','reserved_cost_minor','unit_price_minor','billable_duration_us','actual_billable_duration_us')

def charge(rate, micros):
    return (rate*micros+999999)//1000000

def round_reserve(micros):
    return ((micros+9999)//10000)*10000

def valid_snapshot(model, payload):
    if model!='happywan' or payload.get('settlement_policy')!=POLICY:return False
    rate=payload.get('unit_price_minor'); cap=payload.get('billable_duration_us'); reserve=payload.get('reserved_cost_minor')
    return (type(rate) is int and rate>0 and type(cap) is int and 4_000_000<=cap<=90_000_000 and cap%10000==0
        and type(reserve) is int and reserve==charge(rate,cap))

def actual_cost(model,payload,micros):
    if not valid_snapshot(model,payload) or type(micros) is not int or micros%10000 or not 4_000_000<=micros<=payload['billable_duration_us']:
        return None
    return charge(payload['unit_price_minor'],micros)

def parse_usage(value):
    if isinstance(value,bool) or not isinstance(value,(str,int,float,Decimal)):return None
    if len(str(value))>100:return None
    try:
        # Bounds before multiplication prevent huge exponent expansion.
        value=Decimal(str(value))
        if not value.is_finite() or not 4<=value<=90:return None
        micros=value*1000000
        if micros!=int(micros) or int(micros)%10000 or value!=Decimal(int(micros)//10000)/100:return None
        return int(micros)
    except (InvalidOperation,ValueError,TypeError):return None

def reserved_cost(model,payload,cost,done):
    if payload.get('settlement_policy') is None:return cost
    if not valid_snapshot(model,payload):return None
    if done:
        if actual_cost(model,payload,payload.get('actual_billable_duration_us'))!=cost:return None
    elif payload.get('actual_billable_duration_us') is not None or payload['reserved_cost_minor']!=cost:return None
    return payload['reserved_cost_minor']

def captured_evidence(model,payload,cost,held,status,debit,refund):
    reserved=reserved_cost(model,payload,cost,True)
    return (type(reserved) is int and 0<cost<=reserved and held==reserved and status=='captured'
        and debit==-reserved and refund==((reserved-cost) or None))

def evidence_columns(job):
    return tuple((job.payload[key].as_string() if key=='settlement_policy' else job.payload[key].as_integer()).label(key) for key in KEYS)

def evidence_payload(row):
    return {key:getattr(row,key) for key in KEYS}
