import unittest,tempfile,threading,urllib.request,copy
from unittest.mock import patch
import sync_data as sd,app,history
from sync_data import *
from engine import plan
D=read()
class Tests(unittest.TestCase):
    def test_all(self):
        for h in CAT:
            for r in range(17):
                x=plan(D,dict(hero=h,room=r,offers={'Unknown':42}))
                self.assertTrue(x['skills'] and x['targets'] and x['augment'])
                self.assertEqual(x['hero'],CAT[h][0])
                self.assertEqual(bool(x['picks']),r in history.SHOPS)
    def test_dynamic(self):
        s=dict(hero='sniper',room=6,gold=1900,offers={'Ballista':1800})
        self.assertIn('可买',plan(D,s)['picks'][0][1])
        self.assertIn('留钱',plan(D,dict(s,room=13,life=800,missing=True))['picks'][0][1])
        self.assertNotIn('Ballista',plan(D,dict(s,owned=['Ballista']))['targets'])
        self.assertEqual(plan(D,dict(s,owned=['Dragon Lance','Enchanted Quiver']))['targets'][0],'Ballista')
        self.assertTrue(plan(D,dict(s,skill='Shrapnel'))['augment'][0].startswith('Shrapnel'))
        self.assertIn('搭档',str(plan(D,dict(s,team=['largo']))['messages']))
    def test_rollback(self):
        with tempfile.TemporaryDirectory() as t,patch.object(sd,'CACHE',Path(t)/'temp.json'):
            publish(D)
            bad=copy.deepcopy(D)
            bad['heroes'].pop('lina')
            with self.assertRaises(ValueError):publish(bad)
            self.assertEqual(read(),D)
            sd.CACHE.write_text('bad json')
            self.assertEqual(read()['checked'],0)
    def test_http(self):
        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with app.ThreadingHTTPServer(('127.0.0.1',0),app.Handler) as server:
            t=threading.Thread(target=server.serve_forever,daemon=True)
            t.start()
            url='http://127.0.0.1:'+str(server.server_port)
            try:
                with opener.open(url) as resp:
                    self.assertIn(b'Midway',resp.read())
                for k in CAT:
                    req=urllib.request.Request(url+'/plan',json.dumps(dict(hero=k)).encode(),{'Content-Type':'application/json'})
                    with opener.open(req) as resp:
                        self.assertEqual(json.load(resp)['hero'],CAT[k][0])
                req=urllib.request.Request(url+'/plan',json.dumps(dict(hero='sniper')).encode(),
                                           {'Content-Type':'application/json; charset=utf-8'})
                with opener.open(req) as resp:
                    self.assertEqual(json.load(resp)['hero'],CAT['sniper'][0])
                bad=urllib.request.Request(url+'/plan',json.dumps([1,2]).encode(),
                                           {'Content-Type':'application/json; charset=utf-8'})
                with opener.open(bad) as resp:
                    self.assertEqual(json.load(resp),{'error':'请求体必须为 JSON 对象'})
            finally:server.shutdown()
    def test_dedup(self):
        s=dict(patch='example',difficulty=5,depth=0,route='regular',hero='lina',room=6,scene='shop',state_key='x',offered=['a','b'])
        rows=[dict(s,chosen='a' if i<40 else 'b',match_id=str(i),won=i<40) for i in range(80)]
        self.assertEqual(history.compare(s,['a','b'],rows*2),({'a':1,'b':0},{'a':40,'b':40}))
    def test_html(self):
        self.assertEqual(clean('<p>a</p><script>x</script><table><tr><td>b</td><td>1</td></tr></table>'),'a\nb 1')
if __name__=='__main__':unittest.main()
