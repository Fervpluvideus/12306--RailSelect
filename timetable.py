"""Optional CC BY 4.0 timetable snapshot, used only to suggest live query intervals."""
from pathlib import Path
import csv,zipfile,io,math,json,urllib.request
from collections import defaultdict
from functools import lru_cache
ROOT=Path(__file__).resolve().parent
FEED=ROOT/'vendor'/'railway_gtfs.zip'
SOURCE='https://github.com/wensimehrp/chinese-railway-gtfs'
def fetch():
    # One public release download at build time, not repeated scraping per visitor.
    try:
        req=urllib.request.Request('https://api.github.com/repos/wensimehrp/chinese-railway-gtfs/releases/latest',headers={'User-Agent':'RailSelect/1.0'})
        with urllib.request.urlopen(req,timeout=12) as f: rel=json.load(f)
        assets=[a for a in rel.get('assets',[]) if a.get('name','').lower().endswith('.zip') and 0<a.get('size',0)<=40000000]
        if not assets:raise ValueError('no suitable GTFS zip')
        asset=assets[0]
        with urllib.request.urlopen(asset['browser_download_url'],timeout=25) as f: data=f.read(40000001)
        if len(data)>40000000:raise ValueError('feed too large')
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if not all(any(n.rsplit('/',1)[-1]==x for n in z.namelist()) for x in ('stops.txt','stop_times.txt','trips.txt')):raise ValueError('invalid GTFS archive')
        FEED.parent.mkdir(exist_ok=True);FEED.write_bytes(data)
        FEED.with_suffix('.json').write_text(json.dumps({'source':SOURCE,'release':rel.get('tag_name'),'published_at':rel.get('published_at'),'license':'CC BY 4.0'}),encoding='utf-8')
        print('GTFS timetable loaded:',rel.get('tag_name'),flush=True)
    except Exception as e:print('GTFS optional download unavailable:',type(e).__name__,str(e)[:160],flush=True)
class Topology:
    def __init__(self,path=FEED):
        self.coords={}; self.stops={}; self.out=defaultdict(set);self.incoming=defaultdict(set)
        self.available=False;self.meta={}
        if not path.exists():return
        try:
            with zipfile.ZipFile(path) as z:
                def records(name):
                    n=next(n for n in z.namelist() if n.rsplit('/',1)[-1]==name)
                    with z.open(n) as f:yield from csv.DictReader(io.TextIOWrapper(f,encoding='utf-8-sig'))
                for r in records('stops.txt'):
                    n=r['stop_name'].strip()
                    self.stops[r['stop_id']]=n
                    try:self.coords[n]=(float(r['stop_lat']),float(r['stop_lon']))
                    except (ValueError,KeyError):pass
                trips={r['trip_id'] for r in records('trips.txt') if '全线' not in (r.get('trip_short_name','')+r.get('trip_headsign',''))}
                seq=defaultdict(list)
                for r in records('stop_times.txt'):
                    if r['trip_id'] in trips and r['stop_id'] in self.stops:seq[r['trip_id']].append((int(r['stop_sequence']),self.stops[r['stop_id']]))
                # Station -> trip IDs, and trip -> ordered stops. Avoid dense all-pairs graph.
                self.routes=[tuple(dict.fromkeys(n for _,n in sorted(items))) for items in seq.values() if len(items)>1]
                self.by_station=defaultdict(list)
                for i,route in enumerate(self.routes):
                    for j,n in enumerate(route): self.by_station[n].append((i,j))
            self.available=bool(self.routes)
            meta=path.with_suffix('.json')
            if meta.exists():self.meta=json.loads(meta.read_text(encoding='utf-8'))
        except Exception:
            self.available=False
    def names(self,n):
        if n in self.by_station:
            # 12306 city-level search can return several physical stations.
            return [s for s in self.by_station if s==n or s in [n+x for x in ('东','西','南','北')]]
        return [s for s in self.by_station if s.startswith(n)][:8]
    @lru_cache(maxsize=256)
    def neighbors(self,n,reverse=False):
        counts=defaultdict(int)
        if not self.available:return {}
        for st in self.names(n):
            for i,j in self.by_station[st]:
                for other in (self.routes[i][:j] if reverse else self.routes[i][j+1:]):
                    if other!=st:counts[other]+=1
        return dict(counts)
    def distance(self,a,b):
        if a not in self.coords or b not in self.coords:return None
        x,y=self.coords[a];u,v=self.coords[b]
        return math.hypot(x-u,(y-v)*math.cos(math.radians((x+u)/2)))
    def hubs(self,a,b,limit=20):
        if not self.available:return []
        f=self.neighbors(a);r=self.neighbors(b,True)
        def quality(n):
            v=self.distance(a,n);w=self.distance(n,b);direct=self.distance(a,b)
            detour=(v+w)/max(.1,direct) if None not in (v,w,direct) else 1
            return math.log1p(f.get(n,0))+math.log1p(r.get(n,0))-max(0,detour-1)*3
        shared=sorted(set(f)&set(r),key=lambda n:(-quality(n),n))
        ends=[n for n in (sorted(f,key=lambda n:-f[n])[:limit//2]+sorted(r,key=lambda n:-r[n])[:limit//2]) if n not in shared[:limit]]
        return list(dict.fromkeys(shared[:limit]+ends))[:limit]
@lru_cache(maxsize=1)
def topology():return Topology()
if __name__=='__main__':fetch()
