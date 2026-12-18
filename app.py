"""Local-only evaluation workbench and CLI. Python 3.10+, no dependencies."""
import argparse
import json
import re
import threading
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import engine

HERE=Path(__file__).resolve().parent
STATIC={'/':('index.html','text/html'),'/app.js':('app.js','text/javascript'),
        '/style.css':('style.css','text/css'),'/example.json':('../examples/http-suite.json','application/json'),
        '/replay.json':('../examples/replay.json','application/json')}


class Workbench:
    def __init__(self,history):
        self.history=history
        self.lock=threading.Lock()
        self.jobs={}

    def start(self,plan):
        with self.lock:
            if any(j['status']=='running' for j in self.jobs.values()):
                raise ValueError('有评测正在执行，请在本轮结束后再试。')
            if len(self.jobs)>=30:
                self.jobs.pop(next(iter(self.jobs)))
            key=uuid.uuid4().hex
            job={'status':'running','total':len(plan[0]['cases'])*len(plan[1]),'done':0}
            self.jobs[key]=job
        def worker():
            try:
                raw=engine.run(plan,lambda n:job.update(done=n))
                self.history.save(raw)
                job.update(run=raw['id'],status='done')
            except Exception:
                job.update(status='error',message='评测执行异常，请检查评测配置和数据目录。')
        threading.Thread(target=worker,daemon=True).start()
        return key


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def send_data(self,code,value,mime='application/json'):
        if not isinstance(value,bytes):
            value=json.dumps(value,ensure_ascii=False,allow_nan=False).encode()
        self.send_response(code)
        self.send_header('Content-Type',mime+'; charset=utf-8')
        self.send_header('Content-Length',str(len(value)))
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Content-Security-Policy',"default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(value)

    def allowed(self):
        port=self.server.server_port
        host=self.headers.get('Host','')
        return host in (f'127.0.0.1:{port}',f'localhost:{port}') and self.headers.get('Origin','http://'+host)=='http://'+host

    def do_GET(self):
        if not self.allowed():
            return self.send_data(403,{'error':'仅开放本机同源访问。'})
        parts=urlsplit(self.path)
        path=parts.path
        w=self.server.workbench
        try:
            if path in STATIC:
                file,mime=STATIC[path]
                return self.send_data(200,(HERE/'web'/file).read_bytes(),mime)
            if path=='/api/suites':
                return self.send_data(200,engine.catalog())
            if path=='/api/runs':
                return self.send_data(200,w.history.recent())
            if re.fullmatch(r'/api/runs/[a-f0-9]{16}',path):
                raw=w.history.load(path.split('/')[-1])
                return self.send_data(200,engine.report(raw,parse_qs(parts.query).get('level',[None])[0]))
            if path.startswith('/api/jobs/'):
                job=w.jobs.get(path.split('/')[-1])
                if job:
                    return self.send_data(200,job.copy())
            self.send_data(404,{'error':'没有找到该资源。'})
        except ValueError as exc:
            self.send_data(400,{'error':str(exc)})

    def do_POST(self):
        if not self.allowed() or self.headers.get_content_type()!='application/json':
            return self.send_data(403,{'error':'请在本机工作台提交 JSON 请求。'})
        if self.path not in ('/api/runs','/api/replay'):
            return self.send_data(404,{'error':'没有找到该接口。'})
        try:
            size=int(self.headers.get('Content-Length','0'))
            if not 0<size<=160000:
                raise ValueError('请求大小应介于 1 字节和 160 KB 之间。')
            data=json.loads(self.rfile.read(size).decode('utf-8-sig'))
            json.dumps(data,ensure_ascii=False,allow_nan=False).encode('utf-8')
            if self.path=='/api/replay':
                from replay import parse_replay
                raw=parse_replay(data)
                self.server.workbench.history.save(raw)
                return self.send_data(201,{'run':raw['id']})
            plan=engine.prepare(data,self.server.server_port)
            key=self.server.workbench.start(plan)
            self.send_data(202,{'job':key})
        except (ValueError,TypeError,RecursionError) as exc:
            self.send_data(400,{'error':str(exc)})


def create_server(port,db_path=engine.DB):
    server=ThreadingHTTPServer(('127.0.0.1',port),Handler)
    history=engine.History(db_path)
    if not history.recent():
        history.save(engine.run(engine.prepare({'suite':'calendar'})))
    server.workbench=Workbench(history)
    return server


def serve(port,browse=False):
    server=create_server(port)
    url=f'http://127.0.0.1:{server.server_port}/'
    print('AgentLab  '+url+'  (Ctrl+C to stop)',flush=True)
    if browse:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def main():
    parser=argparse.ArgumentParser(description='AgentLab 本机评测工作台')
    parser.add_argument('--port',type=int,default=8765)
    parser.add_argument('--open',action='store_true')
    sources=parser.add_mutually_exclusive_group()
    sources.add_argument('--eval',choices=['calendar','support','sql'],help='离线运行评测并输出 JSON')
    sources.add_argument('--replay',type=Path,help='对双版本 JSON 记录重新判分')
    parser.add_argument('--level',choices=engine.LEVELS,default='state')
    parser.add_argument('--strict',action='store_true',help='候选未全通过时返回非零退出码')
    args=parser.parse_args()
    if args.eval or args.replay:
        if args.replay:
            from replay import parse_replay
            try:
                raw=parse_replay(json.loads(args.replay.read_text(encoding='utf-8-sig')))
            except (ValueError,OSError) as exc:
                parser.error(str(exc))
        else:
            raw=engine.run(engine.prepare({'suite':args.eval}))
        info=engine.report(raw,args.level)
        print(json.dumps(info,ensure_ascii=False,indent=2))
        return int(args.strict and info['gate']!='pass')
    serve(args.port,args.open)
    return 0


if __name__=='__main__':
    raise SystemExit(main())
