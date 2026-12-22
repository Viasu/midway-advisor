import json,threading,time,sys,webbrowser,os
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from sync_data import read,sync,ROOT,CAT
from engine import plan
from history import refresh_records
from midway.service import Sessions
from midway.data.research import ResearchJournal
sessions=Sessions()
research=ResearchJournal(Path(os.environ.get('MIDWAY_RESEARCH_PATH', ROOT/'research-journal.json')))
state=read()
status='使用离线快照'
def progress(key,j,hero):
    global status
    status=('MidwayStats' if key=='ms' else 'DotaCounterPick')+f' 检查中 {j}/{len(CAT)} · {hero} · 仍可使用原快照'
def update():
    global state,status
    while True:
        try:
            status='正在后台核验两站，期间沿用原快照'
            status=sync(progress=progress)
            state=read()
        except Exception as ex:status='未更新，保留原快照 · '+str(ex)[:100]
        if (ROOT/'events.json').exists():
            try:status+=' · OpenDota 已核对 '+str(len(refresh_records()))+' 条记录'
            except Exception as ex:status+=' · OpenDota 未更新 '+str(ex)[:70]
        time.sleep(21600)
class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def send(self,obj,mime='application/json'):
        body=obj if isinstance(obj,bytes) else json.dumps(obj,ensure_ascii=False).encode()
        self.send_response(200)
        self.send_header('Content-Type',mime+'; charset=utf-8')
        self.send_header('Cache-Control','no-store')
        self.end_headers()
        self.wfile.write(body)
    def do_GET(self):
        if self.path=='/':self.send((ROOT/'index.html').read_bytes(),'text/html')
        elif self.path=='/panel':self.send((ROOT/'panel.html').read_bytes(),'text/html')
        elif self.path=='/heroes':self.send(CAT)
        else:self.send_error(404)
    def do_POST(self):
        ctype=(self.headers.get('Content-Type') or '').split(';',1)[0].strip().lower()
        if self.path not in ('/plan','/run','/end','/watch','/heartbeat','/history','/research/record','/research/associate') or ctype!='application/json':return self.send_error(400)
        try:
            n=int(self.headers['Content-Length'])
            if not 0<n<50000:raise ValueError('输入过长')
            data=json.loads(self.rfile.read(n))
            if not isinstance(data,dict):raise ValueError('请求体必须为 JSON 对象')
            if self.path=='/run':
                session=sessions.start(state)
                if data.get('desktop') and data['desktop']==getattr(self.server,'desktop_key',None):
                    self.server.bind_run(sessions.get(session['run_id']))
                return self.send(session)
            if self.path=='/end':
                sessions.get(data['run_id'],end=True)
                return self.send({'closed':True})
            if self.path=='/watch':
                return self.send(sessions.get(data['run_id']).watch(data.get('after',-1)))
            if self.path=='/history':
                return self.send(sessions.get(data['run_id']).history())
            if self.path=='/research/record':
                row=sessions.get(data['run_id']).record_research(research,data)
                return self.send({'record_id':row['record_id']})
            if self.path=='/research/associate':
                run=sessions.get(data['run_id'])
                rows=research.associate_run(run.id,match_id=data.get('match_id'),won=data.get('won'),opt_in=data.get('opt_in'))
                return self.send({'associated':len(rows)})
            if 'run_id' in data:
                run=sessions.get(data['run_id'])
                if self.path=='/heartbeat':
                    run.renew(data['revision'])
                    result={}
                else:result=run.submit(data)
                note=' · 新数据下局生效' if run.snapshot is not state else ''
                self.send(dict(result,status=status+note))
            else:self.send(dict(plan(state,data),status=status))
        except ConnectionError:pass
        except Exception as e:self.send({'error':str(e)})
if __name__=='__main__':
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    if '--offline' not in sys.argv:threading.Thread(target=update,daemon=True).start()
    addr='http://127.0.0.1:'+str(server.server_port)
    print(addr,flush=True)
    if '--no-browser' not in sys.argv:webbrowser.open(addr)
    server.serve_forever()
