"""Compare repair traffic and download time on throwaway HTTP fixtures.
Run from the UniFetch repository root with Python 3.11+. No external sites used.
"""
import argparse
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import random
import re
import statistics
import subprocess
import sys
import tempfile
import threading
import time

ROOT = Path.cwd()
sys.path.insert(0,str(ROOT/'tests'))
from integration import Client

M = 1024**2
class Origin(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_HEAD(self):
        self.serve(True)

    def do_GET(self):
        self.serve(False)

    def serve(self, head):
        if self.path not in ('/file.bin','/paced.bin','/plain.bin'):
            self.send_error(404)
            return
        payload = self.server.payload
        size = len(payload) if self.path=='/file.bin' else 32*M
        rate = 8*M if self.path=='/paced.bin' else 0
        req = self.headers.get('Range')
        first, last = 0, size-1
        if req:
            m = re.fullmatch(r'bytes=(\d+)-(\d*)',req)
            if not m or int(m[1])>=size:
                self.send_error(416)
                return
            first,last = int(m[1]),min(size-1,int(m[2] or size-1))
        row=dict(method=self.command,range=req,sent=0)
        self.server.trace.append(row)
        self.send_response(206 if req else 200)
        if req:
            self.send_header('Content-Range',f'bytes {first}-{last}/{size}')
        self.send_header('Content-Type','application/octet-stream')
        self.send_header('Content-Length',str(last-first+1))
        self.send_header('Accept-Ranges','bytes')
        self.send_header('ETag',f'"fixture-{size}"')
        self.send_header('Connection','close')
        self.end_headers()
        if head:
            return
        start=time.perf_counter()
        try:
            for offset in range(first,last+1,65536):
                part=payload[offset:min(offset+65536,last+1)]
                if rate:
                    target=start+(offset-first+len(part))/rate
                    time.sleep(max(0,target-time.perf_counter()))
                self.wfile.write(part)
                row['sent']+=len(part)
        except OSError:
            row['disconnected']=True

def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()

def run(args,dir):
    env={k:v for k,v in os.environ.items() if not k.lower().endswith('_proxy')}
    p=subprocess.run(args,cwd=dir,capture_output=True,text=True,timeout=60,env=env)
    if p.returncode:
        raise RuntimeError((p.returncode,p.stdout,p.stderr))
    return p.stdout

def damage(path,bad):
    with path.open('r+b') as out:
        for idx in bad:
            out.seek(idx*M)
            out.write(bytes(M))

def wait(c,jid,recovery=False):
    until=time.perf_counter()+45
    while time.perf_counter()<until:
        j=next(j for j in c.api('status')['jobs'] if j['id']==jid)
        if j['state']=='failed' or j['recovery']['failed']:
            raise RuntimeError(j)
        if j['state']=='complete' and (not recovery or not j['recovery']['stage']):
            return j
        time.sleep(.01)
    raise TimeoutError(jid)

def repair(server,c,tmp,aria,results):
    data=server.payload
    sha=hashlib.sha256(data).hexdigest()
    url=c.source+'/file.bin'
    xml=''.join('<hash>'+hashlib.sha256(data[i:i+M]).hexdigest()+'</hash>' for i in range(0,len(data),M))
    meta=tmp/'test.meta4'
    meta.write_text(f'<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<metalink xmlns="urn:ietf:params:xml:ns:metalink"><file name="file.bin">'
            f'<size>{len(data)}</size><hash type="sha-256">{sha}</hash>'
            f'<pieces length="{M}" type="sha-256">{xml}</pieces>'
            f'<url>{url}</url></file></metalink>',encoding='utf-8')
    jid=c.start('/file.bin',threads=4,protection='standard',sha256=sha)
    item=wait(c,jid)
    uf=tmp/'library'/item['location']
    assert digest(uf)==sha
    results['file_sha256']=sha
    results['index_bytes']=item['recovery']['storage']
    results['extra_percent']=100*item['recovery']['storage']/len(data)
    results['repair']=[]
    for case,bad in [('same_group',[0,8,16]),('adjacent',list(range(8))),('single',[45])]:
        for mode in ['UniFetch','aria2_metalink','aria2_whole']:
            server.trace=[]
            dest=tmp/(case+'_'+mode)
            dest.mkdir()
            if mode=='UniFetch':
                path=uf
            else:
                path=dest/'file.bin'
                path.write_bytes(data)
            damage(path,bad)
            broken=digest(path)
            assert broken!=sha
            row=dict(case=case,blocks=bad,tool=mode,damaged_sha256=broken)
            if mode=='UniFetch':
                c.api('recovery',id=jid,action='scan')
                scan=wait(c,jid,True)['recovery']
                assert scan['damagedBlocks']==len(bad) and not server.trace
                params={'url':url} if scan['needed']>0 else {}
                c.api('recovery',id=jid,action='repair',**params)
                report=wait(c,jid,True)['recovery']
                assert report['health']=='repaired'
                row['reconstructed']=report['localBytes']
                row['reported_network']=report['networkBytes']
            else:
                common=[aria,'--no-conf','--check-integrity=true','--auto-file-renaming=false',
                        '--allow-overwrite=true','--summary-interval=0','--file-allocation=none','--dir=.']
                options=['--metalink-file='+str(meta)] if mode=='aria2_metalink' else ['--checksum=sha-256='+sha,url]
                run(common+options,dest)
            row['output_sha256']=digest(path)
            assert row['output_sha256']==sha
            row['requests']=server.trace
            row['bytes']=sum(x['sent'] for x in server.trace)
            if mode=='UniFetch':
                assert row['reported_network']==row['bytes']
            results['repair'].append(row)
            print(case,mode,row['bytes']/M,'MiB',server.trace,flush=True)
    c.api('action',action='remove',id=jid)

def speed(server,c,tmp,aria,results):
    results['downloads']=[]
    sha=hashlib.sha256(server.payload[:32*M]).hexdigest()
    results['test32_sha256']=sha
    def timed(endpoint,mode):
        server.trace=[]
        uri=c.source+endpoint
        if mode=='UniFetch_auto':
            start=time.perf_counter()
            jid=c.start(endpoint,threads=0,sha256=sha)
            job=wait(c,jid)
            path=tmp/'library'/job['location']
            elapsed=time.perf_counter()-start
            assert job['hash']==sha
        else:
            path=tmp/'output.bin'
            if mode=='curl_single':
                cmd=['curl.exe','-q','--noproxy','*','-fsS','-o',str(path),uri]
            else:
                cmd=[aria,'--no-conf','--check-integrity=true','--checksum=sha-256='+sha,
                    '--file-allocation=none','--summary-interval=0','--dir=.','--out=output.bin',
                    '--split=12','--max-connection-per-server=12','--min-split-size=1M',uri]
            start=time.perf_counter()
            run(cmd,tmp)
            if mode=='curl_single':
                assert digest(path)==sha
            elapsed=time.perf_counter()-start
        assert digest(path)==sha
        if mode=='UniFetch_auto':
            c.api('action',action='remove',id=jid)
        else:
            path.unlink()
        return dict(endpoint=endpoint,mode=mode,seconds=elapsed,requests=server.trace,sha256=sha)
    modes=['UniFetch_auto','curl_single','aria2_12']
    for mode in modes:
        timed('/plain.bin',mode)
    results['medians']={}
    for endpoint in ['/plain.bin','/paced.bin']:
        for i in range(6):
            order=modes[i%3:]+modes[:i%3]
            if i>=3:
                order=order[::-1]
            for mode in order:
                row=timed(endpoint,mode)
                results['downloads'].append(row)
                print(endpoint,i,mode,round(row['seconds'],3),flush=True)
        results['medians'][endpoint]={mode:statistics.median(row['seconds'] for row in results['downloads']
            if row['mode']==mode and row['endpoint']==endpoint) for mode in modes}
        print(results['medians'][endpoint],flush=True)

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--jar',required=True,type=Path)
    p.add_argument('--aria',required=True,type=Path)
    p.add_argument('--output',required=True,type=Path)
    p.add_argument('--repair-only',action='store_true')
    args=p.parse_args()
    aria=str(args.aria.resolve())
    results={'jar_sha256':digest(args.jar),'aria2':run([aria,'--no-conf','--version'],ROOT).splitlines()[0],
             'curl':run(['curl.exe','-q','--version'],ROOT).splitlines()[0]}
    print(results,flush=True)
    with tempfile.TemporaryDirectory() as scratch, ThreadingHTTPServer(('127.0.0.1',0),Origin) as server:
        tmp=Path(scratch)
        server.request_queue_size=128
        server.socket.listen(128)
        server.payload=memoryview(random.Random(982).randbytes(128*M))
        server.trace=[]
        threading.Thread(target=server.serve_forever,daemon=True).start()
        client=Client(ROOT/'dist/UniFetch/runtime/bin/java.exe',args.jar.resolve(),ROOT,server,tmp/'library')
        try:
            print("Host running",flush=True)
            repair(server,client,tmp,aria,results)
            if not args.repair_only:
                speed(server,client,tmp,aria,results)
            args.output.write_text(json.dumps(results,indent=2),encoding='utf-8')
        finally:
            client.stop()
            server.shutdown()
