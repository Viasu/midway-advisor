"""Public HTML adapters. No client state or player data is sent."""
from pathlib import Path
from html.parser import HTMLParser
import json, os, time, urllib.request, urllib.robotparser, re, tempfile
from datetime import datetime, timezone
ROOT=Path(__file__).resolve().parent
CAT=json.loads((ROOT/'heroes.json').read_text('utf8'))
CACHE=ROOT/'cache.json'
UA="MidwayAdvisor/0.4"
class Visible(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts=[]
        self.skip=0
    def handle_starttag(self,t,attrs):
        if t in ('style','script','noscript','svg'): self.skip+=1
        if t in ('li','tr','h1','h2','h3','h4','br','p'): self.parts.append('\n')
    def handle_endtag(self,t):
        if t in ('style','script','noscript','svg'): self.skip-=1
        if t in ('li','tr','h1','h2','h3','h4','p'): self.parts.append('\n')
    def handle_data(self,s):
        if not self.skip:self.parts.append(s+' ')
    def result(self):
        return '\n'.join(' '.join(l.split()) for l in ''.join(self.parts).splitlines() if l.strip())
def clean(html):
    parser=Visible()
    parser.feed(html)
    return parser.result()
def val(regex,s):
    m=re.search(regex,s,re.I)
    if not m:raise ValueError('页面缺字段 '+regex)
    return m[1]
def block(s,a,b):
    return s.split(a,1)[1].split(b,1)[0].strip()
def lines(s):
    return [v.strip() for v in s.splitlines() if v.strip()]
def ms(s):
    d={'date':val(r'Updated (.+?)\. Items',s),'base':float(val(r'30\+ minutes it wins ([\d.]+)%',s)),
       'sample':int(val(r'([\d,]+) sampled runs',s).replace(',',''))}
    for key,a,b in [('items','Final Items','Augments'),('aug','Augments','Skill Order'),('start','Starting Souvenirs','Updated')]:
        d[key]={name.strip():[float(p),float(w)] for name,p,w in re.findall(r'^(.+?) +([\d.]+)% +([\d.]+)%',block(s,a,b),re.M)}
    d['skills']=lines(block(s,'Skill Order','Starting Souvenirs'))
    return d
def dp(s):
    d={'date':val(r'Numbers updated on ([^.]+)',s),'base':float(val(r'wins ([\d.]+)% of runs that long',s)),
       'sample':int(val(r'From ([\d,]+) runs of 30\+',s).replace(',',''))}
    for key,a,b in [('start','To start with','Later in the run'),('later','Later in the run','All ')]:
        d[key]=lines(block(s,a,b))[:3]
    d['items']={n.strip().removesuffix(' Event'):[int(k.replace(',','')),float(w)] for n,k,w in re.findall(r'^(.+?) +[\d.]+% have it · ([\d,]+) runs ([\d.]+)%',s,re.M)}
    for key,a,b in [('good','Wins the most with','Wins the least with'),('bad','Wins the least with','Best teams with')]:
        d[key]={n.strip():float(w) for n,w in re.findall(r'^(.+?) +([\d.]+)%',block(s,a,b),re.M)}
    return d
def validate(d):
    if set(d['heroes'])!=set(CAT):raise ValueError('英雄名单不完整')
    for k,h in d['heroes'].items():
        a,b=h['ms'],h['dp']
        if not (len(a['items'])>=5 and len(a['start'])>=3 and len(a['aug'])>=3 and len(a['skills'])>=6
                and len(b['items'])>=3 and b['start'] and b['later'] and b['good'] and b['bad']):
            raise ValueError('数据不完整 '+k)
        for src in (a,b):
            if not src['date'] or not 0<=src['base']<=100 or src['sample']<=0: raise ValueError(k)
            for row in src['items'].values():
                if not 0<=row[1]<=100:raise ValueError(k)
    return d
def read():
    for path in (CACHE,ROOT/'seed.json'):
        try:return validate(json.loads(path.read_text('utf8')))
        except (OSError,ValueError,TypeError,KeyError,AttributeError,IndexError):pass
    raise ValueError('缺少有效快照')
def publish(data):
    validate(data)
    with tempfile.NamedTemporaryFile(dir=CACHE.parent,delete=False,mode='w',encoding='utf8') as f:
        json.dump(data,f,ensure_ascii=False)
    os.replace(f.name,CACHE)
def get(url):
    with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':UA}),timeout=10) as r:
        if r.geturl().split('/')[2]!=url.split('/')[2]:raise ValueError('域名跳转')
        return r.read(4000000).decode('utf8')
def sync(force=False,progress=None):
    try:old=read()
    except ValueError:old={'checked':0}
    if not force and 0<=time.time()-old['checked']<21600:return '本地缓存有效'
    new={'checked':time.time(),'heroes':{k:{} for k in CAT}}
    for i,key,parse in [(2,'ms',ms),(3,'dp',dp)]:
        host='/'.join(next(iter(CAT.values()))[i].split('/')[:3])
        policy=urllib.robotparser.RobotFileParser()
        try:policy.parse(get(host+'/robots.txt').splitlines())
        except urllib.error.HTTPError as e:
            if e.code!=404:raise
            policy.parse([])
        for j,(k,entry) in enumerate(CAT.items(),1):
            if progress:progress(key,j,entry[0])
            url=entry[i]
            if not policy.can_fetch(UA,url):raise PermissionError('站点不允许同步 '+url)
            time.sleep(max(2,policy.crawl_delay(UA) or 0))
            try:
                s=clean(get(url))
            except urllib.error.HTTPError as err:
                if err.code not in (502,503,504):raise
                time.sleep(8)
                s=clean(get(url))
            except (TimeoutError,urllib.error.URLError):
                time.sleep(8)
                s=clean(get(url))
            if entry[1].lower() not in s.lower():raise ValueError('英雄页不匹配 '+k)
            parsed=parse(s)
            if 'heroes' in old:
                fmt='%b %d, %Y, %I:%M %p UTC' if key=='ms' else '%d %B %Y'
                prior=old['heroes'][k][key]
                if datetime.strptime(parsed['date'],fmt)<datetime.strptime(prior['date'],fmt):
                    raise ValueError('拒绝回退较旧的数据 '+k)
            new['heroes'][k][key]=parsed
    publish(new)
    return '已更新全部 '+str(len(CAT))+' 个英雄'
if __name__=='__main__':print(sync(True))
