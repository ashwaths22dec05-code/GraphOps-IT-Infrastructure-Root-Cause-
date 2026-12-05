"""GraphOps: local infrastructure dependency and root cause analysis."""
import argparse, base64, copy, json, logging, os, threading, time, uuid
from collections import deque
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, quote
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

BASE = Path(__file__).resolve().parent
STATUSES = {'healthy','degraded','failed'}
NODES = [dict(id=i,name=n,kind=k,team=t,x=x,y=y) for i,n,k,t,x,y in [
 ('web','Web storefront','Application','Frontend',110,90),('admin','Admin portal','Application','Frontend',370,90),('gateway','API gateway','Gateway','Platform',240,210),('auth','Auth service','Service','Identity',95,335),('orders','Order service','Service','Commerce',265,335),('payment','Payment service','Service','Payments',445,335),('worker','Order worker','Service','Commerce',625,335),('db','PostgreSQL','Database','Data platform',165,475),('cache','Redis cache','Cache','Platform',365,475),('queue','Message queue','Queue','Platform',565,475),('host','Compute host','Server','Infrastructure',365,605),('dns','Internal DNS','Network','Infrastructure',675,210)]]
EDGES = [dict(source=a,target=b) for a,b in [('web','gateway'),('admin','gateway'),('gateway','auth'),('gateway','orders'),('gateway','payment'),('gateway','dns'),('auth','db'),('auth','cache'),('orders','db'),('orders','cache'),('orders','queue'),('payment','db'),('worker','queue'),('worker','db'),('db','host'),('cache','host'),('queue','host'),('dns','host')]]
SCENARIOS = {'database':('db','failed','Database connection refused'), 'host':('host','failed','Compute host unreachable'), 'cache':('cache','degraded','Cache latency exceeded threshold'), 'dns':('dns','failed','DNS resolution failed')}
# A -> B means A depends on B. Paths are bounded to 12 hops in both modes.
PATHS = '''MATCH (a:GraphOpsAsset {id:$id})
MATCH p=(a)-[:DEPENDS_ON*0..12]->(b:GraphOpsAsset)
WHERE all(n IN nodes(p) WHERE single(m IN nodes(p) WHERE m = n))
RETURN b.id AS id, [n IN nodes(p) | n.id] AS path'''
IMPACT = '''MATCH (b:GraphOpsAsset {id:$id})
MATCH p=(a:GraphOpsAsset)-[:DEPENDS_ON*1..12]->(b)
WHERE all(n IN nodes(p) WHERE single(m IN nodes(p) WHERE m = n))
RETURN a.id AS id, [n IN nodes(p) | n.id] AS path'''
GRAPH = '''MATCH (a:GraphOpsAsset) RETURN properties(a) AS asset ORDER BY a.id'''
LINKS = '''MATCH (a:GraphOpsAsset)-[:DEPENDS_ON]->(b:GraphOpsAsset)
RETURN a.id AS source,b.id AS target ORDER BY source,target'''
SET_STATUS = '''MATCH (a:GraphOpsAsset {id:$id})
WITH a,a.status AS previous
SET a.status=$status
CREATE (e:GraphOpsEvent {id:$event, asset:$id, previous:previous, status:$status, reason:$reason, at:$at})
CREATE (e)-[:AFFECTS]->(a)
RETURN properties(e) AS event'''

def now(): return datetime.now(timezone.utc).isoformat(timespec='milliseconds')

def shortest_rows(rows):
    best = {}
    for row in rows:
        k,p = row['id'],row['path']
        if k not in best or (len(p),p)<(len(best[k]),best[k]): best[k]=p
    return best

class MemoryStore:
    mode='demo'
    def __init__(self): self.reset()
    def reset(self):
        self.nodes={n['id']:dict(n,status='healthy') for n in NODES}; self.events=[]
    def graph(self): return copy.deepcopy(list(self.nodes.values())), copy.deepcopy(EDGES)
    def paths(self,id,reverse=False):
        adj={n:[] for n in self.nodes}
        for e in EDGES:
            a,b=e['source'],e['target']; adj[b if reverse else a].append(a if reverse else b)
        best={id:[id]}; q=deque([id])
        while q:
            a=q.popleft()
            if len(best[a])>12: continue
            for b in sorted(adj[a]):
                if b not in best:
                    best[b]=best[a]+[b]; q.append(b)
        if reverse: return {k:list(reversed(v)) for k,v in best.items() if k!=id}
        return best
    def change(self,id,status,reason):
        n=self.nodes[id]; e=dict(id=str(uuid.uuid4()),asset=id,previous=n['status'],status=status,reason=reason,at=now())
        n['status']=status; self.events.insert(0,e); return e
    def history(self): return copy.deepcopy(self.events[:100])

class Neo4jStore:
    mode='neo4j'
    def __init__(self):
        self.url=os.getenv('NEO4J_HTTP_URL','http://127.0.0.1:7474').rstrip('/')+'/db/'+quote(os.getenv('NEO4J_DATABASE','neo4j'),safe='')+'/query/v2'
        self.auth='Basic '+base64.b64encode((os.getenv('NEO4J_USER','neo4j')+':'+os.getenv('NEO4J_PASSWORD','graphops-demo-2026')).encode()).decode()
    def query(self,statement,**params):
        req=Request(self.url,data=json.dumps(dict(statement=statement,parameters=params)).encode(),headers={'Authorization':self.auth,'Content-Type':'application/json','Accept':'application/json'},method='POST')
        try:
            with urlopen(req,timeout=15) as r: result=json.load(r)
        except HTTPError as e:
            raise RuntimeError(f'Neo4j HTTP error {e.code}: {e.read(1500).decode(errors="replace")}') from e
        except (URLError,TimeoutError) as e: raise RuntimeError('Cannot reach Neo4j Query API. Check server and credentials.') from e
        if result.get('errors'): raise RuntimeError(str(result['errors']))
        data=result.get('data',{}); return [dict(zip(data.get('fields',[]),row)) for row in data.get('values',[])]
    def seed(self):
        self.query('CREATE CONSTRAINT graphops_asset_id IF NOT EXISTS FOR (a:GraphOpsAsset) REQUIRE a.id IS UNIQUE')
        self.query('UNWIND $nodes AS n MERGE (a:GraphOpsAsset {id:n.id}) ON CREATE SET a.status="healthy" SET a += n',nodes=NODES)
        self.query('UNWIND $edges AS e MATCH (a:GraphOpsAsset {id:e.source}),(b:GraphOpsAsset {id:e.target}) MERGE (a)-[:DEPENDS_ON]->(b)',edges=EDGES)
    def reset(self):
        self.query('MATCH (a:GraphOpsAsset) SET a.status="healthy"')
        self.query('MATCH (e:GraphOpsEvent) DETACH DELETE e')
    def graph(self): return [r['asset'] for r in self.query(GRAPH)],self.query(LINKS)
    def paths(self,id,reverse=False): return shortest_rows(self.query(IMPACT if reverse else PATHS,id=id))
    def change(self,id,status,reason):
        rows=self.query(SET_STATUS,id=id,status=status,reason=reason,event=str(uuid.uuid4()),at=now())
        if not rows: raise KeyError(id)
        return rows[0]['event']
    def history(self): return [r['event'] for r in self.query('MATCH (e:GraphOpsEvent) RETURN properties(e) AS event ORDER BY e.at DESC,e.id DESC LIMIT 100')]

class GraphOps:
    def __init__(self,store): self.store=store; self.lock=threading.RLock()
    def snapshot(self):
        nodes,edges=self.store.graph(); impacted=set()
        for n in nodes:
            if n['status']!='healthy': impacted.update(self.store.paths(n['id'],True))
        for n in nodes:
            n['effective']='impacted' if n['status']=='healthy' and n['id'] in impacted else n['status']
        counts={s:sum(n['effective']==s for n in nodes) for s in ['healthy','impacted','degraded','failed']}
        return dict(mode=self.store.mode,nodes=nodes,edges=edges,counts=counts,events=self.store.history())
    def assets(self): return {n['id']:n for n in self.store.graph()[0]}
    def analyze(self,id):
        assets=self.assets()
        if id not in assets: raise KeyError(id)
        paths=self.store.paths(id); abnormal={k for k in paths if assets[k]['status']!='healthy'}
        # A terminal abnormal dependency is a stronger explanation than its abnormal consumer.
        downstream={k:set(self.store.paths(k)) & (abnormal-{k}) for k in abnormal}
        roots=[k for k in abnormal if not downstream[k]]; cyclic=bool(abnormal and not roots)
        if cyclic: roots=list(abnormal)
        candidates=[]
        for k in roots:
            impact=self.store.paths(k,True)
            candidates.append(dict(asset=assets[k],path=paths[k],hops=len(paths[k])-1,impact_count=len(impact),affected=[dict(asset=assets[a],path=p) for a,p in sorted(impact.items(),key=lambda kv:(len(kv[1]),kv[0]))]))
        candidates.sort(key=lambda c:(c['asset']['status']!='failed',-c['impact_count'],c['hops'],c['asset']['id']))
        ownimpact=self.store.paths(id,True)
        return dict(target=assets[id],candidates=candidates,cyclic=cyclic,dependencies=[dict(asset=assets[k],path=p) for k,p in sorted(paths.items(),key=lambda kv:(len(kv[1]),kv[0])) if k!=id],impact=[dict(asset=assets[k],path=p) for k,p in sorted(ownimpact.items(),key=lambda kv:(len(kv[1]),kv[0]))],explanation='Likely causes are abnormal dependencies with no further abnormal dependency. Failed candidates rank above degraded; then blast radius and path length. Relationships show potential impact, not proof of causality.')
    def change(self,id,status,reason):
        if id not in self.assets(): raise KeyError(id)
        if not isinstance(status,str) or status not in STATUSES: raise ValueError('status must be healthy, degraded or failed')
        if not isinstance(reason,str) or len(reason)>300: raise ValueError('reason must be text of at most 300 characters')
        return self.store.change(id,status,reason.strip() or 'Manual health update')
    def simulate(self,scenario):
        if scenario not in SCENARIOS: raise KeyError(scenario)
        return self.change(*SCENARIOS[scenario])

class Handler(BaseHTTPRequestHandler):
    server_version='GraphOps/1.0'
    def send_data(self,status,data,content_type='application/json; charset=utf-8'):
        if not isinstance(data,bytes): data=json.dumps(data,ensure_ascii=False).encode()
        self.send_response(status); self.send_header('Content-Type',content_type); self.send_header('Content-Length',str(len(data))); self.send_header('Cache-Control','no-store'); self.send_header('X-Content-Type-Options','nosniff'); self.end_headers(); self.wfile.write(data)
    def do_GET(self): self.dispatch('GET')
    def do_POST(self): self.dispatch('POST')
    def dispatch(self,method):
        path=urlsplit(self.path).path; app=self.server.app
        static={'/':('index.html','text/html; charset=utf-8'),'/app.js':('app.js','text/javascript; charset=utf-8'),'/style.css':('style.css','text/css; charset=utf-8')}
        try:
            if method=='GET' and path in static:
                file,typ=static[path]; return self.send_data(200,(BASE/'static'/file).read_bytes(),typ)
            data={}
            if method=='POST':
                if self.headers.get('Content-Type','').split(';')[0].strip()!='application/json': return self.send_data(415,{'error':'Use application/json'})
                length=int(self.headers.get('Content-Length',0))
                if not 0<length<=8192: return self.send_data(400,{'error':'Invalid request size'})
                data=json.loads(self.rfile.read(length))
                if not isinstance(data,dict): raise ValueError('JSON object required')
            with app.lock:
                if method=='GET' and path=='/api/graph': result=app.snapshot()
                elif method=='GET' and path.startswith('/api/analyze/'): result=app.analyze(path.split('/')[-1])
                elif method=='GET' and path=='/api/health': app.store.graph(); result={'ok':True,'mode':app.store.mode}
                elif method=='POST' and path=='/api/status': result=app.change(data.get('id'),data.get('status'),data.get('reason',''))
                elif method=='POST' and path=='/api/scenario': result=app.simulate(data.get('scenario'))
                elif method=='POST' and path=='/api/reset': app.store.reset(); result={'ok':True}
                else: return self.send_data(404,{'error':'Route not found'})
            self.send_data(200,result)
        except KeyError: self.send_data(404,{'error':'Unknown asset or scenario'})
        except (ValueError,TypeError): self.send_data(400,{'error':'Invalid request or field values'})
        except Exception:
            logging.exception('Request failed'); self.send_data(503,{'error':'Backend unavailable. Check server logs and Neo4j connection.'})

def make_server(app,host='127.0.0.1',port=8000):
    server=ThreadingHTTPServer((host,port),Handler); server.app=app; return server

def main():
    p=argparse.ArgumentParser(); p.add_argument('--demo',action='store_true'); p.add_argument('--host',default=os.getenv('APP_HOST','127.0.0.1')); p.add_argument('--port',type=int,default=int(os.getenv('APP_PORT','8000'))); args=p.parse_args()
    store=MemoryStore() if args.demo else Neo4jStore()
    if not args.demo:
        for attempt in range(30):
            try: store.seed(); break
            except RuntimeError as e:
                if attempt==29: raise
                print(f'Waiting for Neo4j ({attempt+1}/30): {e}',flush=True); time.sleep(2)
    server=make_server(GraphOps(store),args.host,args.port)
    print(f'GraphOps ({store.mode}) running on http://{args.host}:{args.port}',flush=True)
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally: server.server_close()
if __name__=='__main__': main()
