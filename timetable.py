"""Optional CC BY 4.0 timetable snapshot, used only to suggest live query intervals."""
from pathlib import Path
import csv,zipfile,io,math,json,urllib.request
from collections import defaultdict
from functools import lru_cache
ROOT=Path(__file__).resolve().parent
FEED=ROOT/'vendor'/'railway_gtfs.zip'
SOURCE='https://github.com/wensimehrp/chinese-railway-gtfs'
def fetch():
    # The upstream workflow publishes output_gtfs.zip. Prefer that exact asset.
    limit=128*1024*1024
    candidates=[]; tags={}
    try:
        req=urllib.request.Request('https://api.github.com/repos/wensimehrp/chinese-railway-gtfs/releases?per_page=5',headers={'User-Agent':'RailSelect/1.0','Accept':'application/vnd.github+json'})
        with urllib.request.urlopen(req,timeout=15) as f: releases=json.load(f)
        for rel in releases:
            if rel.get('draft') or rel.get('prerelease'):continue
            print('GTFS release:',rel.get('tag_name'),'assets:',[(a.get('name'),a.get('size')) for a in rel.get('assets',[])],flush=True)
            for a in rel.get('assets',[]):
                if a.get('name')=='output_gtfs.zip':
                    if a.get('size',0)>limit:
                        print('GTFS asset exceeds 128 MiB safety limit',flush=True);continue
                    u=a.get('browser_download_url','')
                    if u.startswith(SOURCE+'/releases/download/'):
                        candidates.append(u);tags[u]=rel
    except Exception as e:print('GTFS metadata unavailable:',type(e).__name__,str(e)[:120],flush=True)
    candidates.append(SOURCE+'/releases/latest/download/output_gtfs.zip')
    FEED.parent.mkdir(exist_ok=True)
    tmp=FEED.with_suffix('.part')
    for url in dict.fromkeys(candidates):
        try:
            req=urllib.request.Request(url,headers={'User-Agent':'RailSelect/1.0'})
            total=0
            with urllib.request.urlopen(req,timeout=45) as f,tmp.open('wb') as out:
                while True:
                    chunk=f.read(262144)
                    if not chunk:break
                    total+=len(chunk)
                    if total>limit:raise ValueError('compressed feed exceeds 128 MiB')
                    out.write(chunk)
            with zipfile.ZipFile(tmp) as z:
                files={n.rsplit('/',1)[-1] for n in z.namelist()}
                if not {'stops.txt','stop_times.txt','trips.txt'}<=files:raise ValueError('missing GTFS tables')
                if sum(x.file_size for x in z.infolist())>512*1024*1024:raise ValueError('uncompressed feed exceeds 512 MiB')
            # Validate the real index before replacing the previous snapshot.
            top=Topology(tmp)
            if not top.available:raise ValueError('GTFS index has no routes')
            tmp.replace(FEED)
            rel=tags.get(url,{})
            FEED.with_suffix('.json').write_text(json.dumps({'source':SOURCE,'release':rel.get('tag_name') or 'latest','published_at':rel.get('published_at'),'license':'CC BY 4.0','stations':len(top.by_station),'routes':len(top.routes),'bytes':total}),encoding='utf-8')
            print('GTFS timetable loaded:',len(top.by_station),'stations;',len(top.routes),'trips;',total,'bytes',flush=True)
            return True
        except Exception as e:
            print('GTFS asset failed:',url,type(e).__name__,str(e)[:160],flush=True)
        finally:
            tmp.unlink(missing_ok=True)
    print('GTFS download unavailable; retaining existing valid snapshot if present',flush=True)
    return False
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
