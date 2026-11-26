#!/usr/bin/env python3
"""Bounded Gemma pilot, retaining all original Qwen evidence and GPU controls."""
import base64,contextlib,io,json,os,signal,sys,time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from common import read,atomic,atomic_bytes,digest,decode_reply
import handoff as h
import base_worker as base
from focus_logic_0463 import (REVISION,PROMPT,SCHEMA,OPTIONS,USER_TEXT,
    parse_label,key_for,candidates,crop_bytes,comparison)

APP=Path(__file__).resolve().parent
VAR=h.VAR; OUT=VAR/'results'; CACHE=VAR/'checkpoints-focus-0463'




def request(state,guard,model,image,prompt,schema,parser,user_text=USER_TEXT):
    raw=(OUT/image['blind_file']).read_bytes();sha=digest(raw)
    if sha!=image['blind_sha256']:raise ValueError('Gegentest-Bild wurde verändert.')
    key=key_for(model,sha,prompt,schema,user_text);path=CACHE/(key+'.json');cached=read(path)
    if cached:
        if cached.get('key')!=key or cached.get('image_sha256')!=sha or cached.get('model_digest')!=model['digest']:
            raise ValueError('Ungültiger Gegentest-Speicherpunkt.')
        if cached['status']=='observed' and parser(cached['raw_response'])!=cached.get('reading'):
            raise ValueError('Veränderte Gegentest-Auswertung.')
        return cached
    payload={'model':model['name'],'stream':False,'think':False,'keep_alive':'3m','format':schema,
        'messages':[{'role':'system','content':prompt},
          {'role':'user','content':user_text,'images':[base64.b64encode(raw).decode()]}],
        'options':OPTIONS}
    # h.monitored_request normally reuses this dict. Clear stale completion
    # flags before an in-flight request is shown on the progress page.
    state['current_request']={}
    reply,minimum,proof=h.monitored_request(state,guard,'current_request',
        'Gemma Einzelbild · '+image['id'],'/api/chat',payload,1800)
    row={'key':key,'model':model['name'],'model_digest':model['digest'],
        'image':image['blind_file'],'image_sha256':sha,'revision':REVISION,
        'prompt_sha256':digest(prompt.encode()),'user_text_sha256':digest(user_text.encode()),
        'raw_response':reply.get('message',{}).get('content',''),
        'stats':{k:reply.get(k) for k in ('done_reason','total_duration','load_duration','prompt_eval_count','eval_count','eval_duration')},
        'min_available_mib':minimum,'gpu':proof,'format':schema}
    try:
        if reply.get('done_reason')=='length':raise ValueError('Modellantwort am Tokenlimit abgeschnitten.')
        row.update(reading=parser(row['raw_response']),status='observed')
    except (ValueError,TypeError,KeyError) as exc:
        row.update(status='invalid_reply',error=str(exc)[:700])
    atomic(path,row);return row






