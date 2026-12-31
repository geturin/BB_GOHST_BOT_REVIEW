"""Offline synchronized, silent comparison of real videos or paired local BMP captures.

All anchors are presentation frames relative to the first displayed image. Inputs are
never downloaded. Game simulation, Ghost inference and alignment are external.
"""
import argparse
import dataclasses
from fractions import Fraction
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unicodedata

ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
VIDEO_EXT = {'.mp4','.mov','.mkv','.webm','.avi','.m4v'}
GAME = Fraction(60)
MAX_CLIP = 18000
MAX_CAPTURE = 900
REPORT_BYTES = 64 << 20


def require(ok, note):
    if not ok:
        raise ValueError(note)


def checked_int(n, low=0, high=2**31-1):
    require(type(n) is int and low <= n <= high, "integer out of range")
    return n


def text_id(name):
    require(isinstance(name,str) and ID.fullmatch(name) and not re.fullmatch(
        r"(?i)con|aux|prn|nul|com[1-9]|lpt[1-9]",name), "invalid point ID")
    return name


def label(s):
    require(isinstance(s,str) and all(c.isprintable() for c in s), "invalid label")
    require(sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in s) <= 16,
            "label exceeds 16 narrow or 8 full-width characters")
    return s


def small_text(path,limit=16*1024**2):
    require(path.is_file() and 0 < path.stat().st_size <= limit, f"missing/oversized file {path.name}")
    return path.read_text(encoding="utf-8-sig")


def unique_points(report):
    rows = report["points"]
    require(isinstance(rows,list) and rows,"empty points")
    out = {}
    for row in rows:
        k = text_id(row["id"])
        require(k.casefold() not in out, "duplicate point ID")
        out[k.casefold()] = row
    return out


def representative(point):
    runs = point["runs"]
    return runs[checked_int(point["representative"],0,len(runs)-1)]


def exec_cmd(args,cwd=None):
    p=subprocess.run(args,cwd=cwd,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    if p.returncode or p.stderr.strip():
        raise ValueError(f"{args[0]} failed. " + p.stderr.decode("utf-8","replace")[-1600:])
    return p.stdout


def probe(path,*args):
    return json.loads(exec_cmd(["ffprobe","-v","error","-protocol_whitelist","file",
                                *args,"-of","json",str(path)]))


def qrate(val):
    q=Fraction(str(val))
    require(1<=q<=240,"frame rate outside 1..240 fps")
    return q


def nearest(q):
    return (2*q.numerator+q.denominator)//(2*q.denominator)


def time_frames(value,rate):
    """Integers designate frames. Strings require explicit f or s."""
    if type(value) is int:
        return checked_int(value)
    require(isinstance(value,str) and re.fullmatch(r"\d{1,9}(?:f|(?:\.\d{1,9})?s)",value),
            "use an integer frame number or a string such as 48f or 0.8s")
    return nearest(Fraction(value[:-1])*(rate if value[-1]=='s' else 1))


def bmp_shape(path):
    require(not path.is_symlink() and path.is_file(),f"missing frame {path.name}")
    with path.open("rb") as f:
        header=f.read(54)
    require(len(header)==54 and header[:2]==b'BM',f"invalid BMP {path.name}")
    width,height,planes,depth,compression=struct.unpack_from('<iiHHI',header,18)
    offset=struct.unpack_from('<I',header,10)[0]
    require(planes==1 and depth in (24,32) and compression==0 and
            0<width<=16384 and 0<abs(height)<=16384 and offset>=54,
            "expected uncompressed 24/32-bit BMP")
    require(path.stat().st_size>=offset+((width*depth+31)//32)*4*abs(height),
            f"truncated BMP {path.name}")
    return width,abs(height)


@dataclasses.dataclass
class Source:
    path: Path
    rate: Fraction
    images: bool

    @classmethod
    def open(cls,path):
        path=Path(path).resolve(strict=True)
        if path.is_dir():
            return cls(path,GAME,True)
        require(path.is_file() and path.suffix.lower() in VIDEO_EXT,"expected local video file or BMP directory")
        streams=probe(path,'-select_streams','v:0','-show_streams')['streams']
        require(len(streams)==1 and not streams[0].get('disposition',{}).get('attached_pic'),
                "missing main video stream")
        stream=streams[0]
        require(stream.get('sample_aspect_ratio','1:1') in ('1:1','0:1','N/A'),"normalize anamorphic video first")
        return cls(path,qrate(stream["r_frame_rate"]),False)

    def check(self,first,last):
        require(first>=0,"not enough lead-in before anchor")
        if self.images:
            dimensions={bmp_shape(self.path/f"{i:04d}.bmp") for i in range(first,last+1)}
            require(len(dimensions)==1,"BMP dimensions changed")
            return
        # Decoded presentation timestamps include reordered H.264 frames.
        obj=probe(self.path,'-select_streams','v:0','-show_entries',
                  'stream=time_base:frame=best_effort_timestamp','-read_intervals',f'%+#{last+65}')
        rows=obj.get('frames',[])
        require(len(rows)>last,"source ends before requested window")
        tb=Fraction(obj['streams'][0]['time_base'])
        pts=[int(r['best_effort_timestamp']) for r in rows[:last+1]]
        # Reject timestamp gaps and VFR. Allow one time-base unit of muxer rounding.
        require(tb>0 and tb*self.rate<=1,"invalid timestamp resolution")
        require(all((not i or t>pts[i-1]) and abs((t-pts[0])*tb-i/self.rate)<=tb
                    for i,t in enumerate(pts)), "timestamp gap or variable frame rate")

    def input(self,anchor,lead,total,rate,hold=0):
        a=time_frames(anchor,self.rate)
        ratio=self.rate/rate
        require(ratio>=1,"refusing to upsample or repeat frames")
        first=a+nearest(-lead*ratio)
        last=a+nearest((total-lead-1)*ratio)
        self.check(first,last)
        base=["-protocol_whitelist","file","-threads","2"]
        if self.images:
            # Escape percent signs in directory names for FFmpeg's image2 pattern reader.
            pattern=self.path.as_posix().replace("%","%%")+'/%04d.bmp'
            base+=['-framerate','60','-start_number',str(first),'-start_number_range','1','-i',pattern]
            trim=f"trim=end_frame={last-first+1}"
        else:
            base+=['-i',str(self.path)]
            trim=f"trim=start_frame={first}:end_frame={last+1}"
        if ratio!=1:
            p,q=ratio.numerator,ratio.denominator
            trim+=f",select='eq(n,{a-first}+floor(((selected_n-{lead})*{2*p}+{q})/{2*q}))'"
        if hold:
            # Only the shorter take is padded. All of its real frames must exist.
            trim+=f",tpad=stop_mode=clone:stop={hold}"
        return base,trim+f",settb={rate.denominator}/{rate.numerator},setpts=N",dict(
            rate=str(self.rate),anchor=a,first=first,last=last,frames=total,held_frames=hold)


def capture_lengths(run):
    """Frame counts before any presentation-only hold, in original then Ghost order."""
    limit=MAX_CAPTURE if 'original_length' in run else 240
    ghost=checked_int(run['length'],1,limit)
    original=checked_int(run.get('original_length',ghost),1,limit)
    return original,ghost


def context_timing(run,context):
    """Map a BBPAIR 3 capture onto the output clock. All ends are exclusive."""
    core=capture_lengths(run)
    require(isinstance(context,(tuple,list)) and len(context)==3,"invalid clip context")
    prefix,a,b=(checked_int(n,0,60) for n in context)
    offset=run.get('first')
    if offset is not None:
        offset=checked_int(offset,0,core[1]-1)
    # Keep at most a second of identical inputs before the first real change.
    # A short original may be entirely in HOLD by the time the movie starts.
    raw=prefix+(offset or 0)
    trim=max(0,raw-60)
    ends=[max(0,prefix+n+t-trim) for n,t in zip(core,(a,b))]
    return dict(trim=trim,branch=raw-trim,frames=max(ends),ends=ends,
                core_ends=[max(0,prefix+n-trim) for n in core])


def _context_receipt(report,point,line,window):
    import selection
    fields=line.split(' ')
    require(len(fields)==8 and ' '.join(fields[:5])==window and
            all(re.fullmatch(r'0|[1-9][0-9]{0,3}',n) for n in fields[5:]),
            "invalid context window")
    context=tuple(map(int,fields[5:]))
    planned=selection.context_lengths(report,point)
    require(context[0]==planned[0] and context[1]<=planned[1] and context[2]<=planned[2],
            "lead or tail differs from context plan")
    return context


def capture_jobs(report,root,only=None):
    """Validate C++ capture identity, window and every Ghost input against the selected run."""
    require(isinstance(report,dict) and report.get('demo') is False, "capture needs a non-demo report")
    replay=report["replay_id"]
    require(isinstance(replay,str) and re.fullmatch(r'[0-9a-f]{16}',replay),"invalid replay key")
    side=checked_int(report["side"],1,2)
    points=unique_points(report)
    require(root.is_dir(),"missing captures directory")
    folders=[p for p in root.iterdir() if p.is_dir() and not p.name.startswith('.')]
    if only is not None:
        folders=[p for p in folders if p.name==text_id(only)]
    require(bool(folders),"no captures found")
    jobs=[]
    for folder in sorted(folders):
        key=text_id(folder.name)
        point=points.get(key.casefold())
        require(point and point["id"]==key and not folder.is_symlink(),f"{key}: unknown point folder")
        run=representative(point)
        original,count=capture_lengths(run)
        v2='original_length' in run
        pair=folder/"pair.txt"
        require(pair.is_file() and not pair.is_symlink() and pair.stat().st_size<=1024+count*2,
                f"{key}: missing or invalid pair.txt")
        lines=pair.read_bytes().decode("ascii").replace("\r\n","\n").removesuffix("\n").split("\n")
        rd=checked_int(point["round"],1,6)
        frame=checked_int(point["frame"],1,14400)
        require(key==f"R{rd}-F{frame}","point identifier disagrees with round/frame")
        window=f"{rd} {frame} {side} {count}"
        context=None
        if len(lines)==3 and lines[0]==f"BBPAIR 3 {replay}":
            context=_context_receipt(report,point,lines[1],window+f" {original}")
        else:
            require(len(lines)==3 and lines[0]==f"BBPAIR {2 if v2 else 1} {replay}" and
                    lines[1]==window+(f" {original}" if v2 else ""),f"{key}: pair header or window mismatch")
        inputs=run["inputs"]
        require(len(inputs)==count and all(isinstance(row,list) and len(row)==3 for row in inputs),
                f"{key}: wrong number of recorded inputs")
        words=bytes(checked_int(row[1],0,255) for row in inputs)
        require(all(1 <= (word & 15) <= 9 for word in words),"invalid direction")
        require(lines[2]==words.hex(),f"{key}: captured inputs differ from representative run")
        lead,tail_a,tail_b=context or (0,0,0)
        extra={}
        if context is not None:
            require(all(1 <= (checked_int(row[0],0,255) & 15) <= 9 for row in inputs),"invalid original input")
            first=next((j for j,(a,b,_) in enumerate(inputs) if a!=b),None)
            require(run.get('first')==first,"first differing input disagrees with report")
            context_timing(run,context)
            extra['context']=context
        counts=dict(original=lead+original+tail_a,ghost=lead+count+tail_b)
        for name,need in counts.items():
            expected={f'{i:04d}.bmp' for i in range(need)}
            src=folder/name
            require(src.is_dir() and not src.is_symlink() and
                    {p.name for p in src.iterdir() if p.suffix.lower()==".bmp"}==expected,
                    f"{key}: expected exactly {need} {name} images starting at 0000.bmp")
        jobs.append(dict(id=key,original=folder/"original",ghost=folder/"ghost",
                         original_anchor=lead,ghost_anchor=lead,lead=lead,duration=count,
                         result=point,verified=True,side=side,frame_counts=counts,**extra))
    return jobs


def batch_jobs(path):
    doc=json.loads(small_text(path))
    rows=doc["jobs"]
    require(isinstance(rows,list) and rows,"empty batch")
    jobs=[]
    for row in rows:
        key=text_id(row["id"])
        meta={}
        if "result" in row:
            report=json.loads(small_text(path.parent/row["result"],REPORT_BYTES))
            point=unique_points(report)[text_id(row.get("point",key)).casefold()]
            meta.update(result=point,demo=report.get('demo') is not False)
        jobs.append(dict(id=key,original=path.parent/row["original"],ghost=path.parent/row["ghost"],
                         original_anchor=row["original_anchor"],ghost_anchor=row["ghost_anchor"],
                         lead=row.get("lead",0),duration=row["duration"],
                         original_label=row.get("original_label",""),ghost_label=row.get("ghost_label",""),
                         **meta))
    return jobs


def pick_font(labels,custom):
    if custom:
        return custom.resolve(strict=True)
    cjk=not ''.join(labels).isascii()
    windows=Path(os.environ.get('WINDIR','C:/Windows'))/'Fonts'
    candidates=([windows/'msyhbd.ttc', Path('/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc'),
                 Path('/System/Library/Fonts/PingFang.ttc')] if cjk else
                [windows/'arialbd.ttf', Path('/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf'),
                 Path('/System/Library/Fonts/Supplemental/Arial Bold.ttf')])
    for f in candidates:
        if f.is_file():
            return f
    raise ValueError("font missing, pass --font path/to/font.ttf")


def graph(tmp,trims,lead,total,w,labels,outcomes,caption,font,ends=None,diff=None,defense=False,timing=None):
    h=w*9//16
    head=w//10+(w//10)%2
    foot=head
    width=2*w
    a,b='64D8FF','FFBD60'
    bg='101C2C'
    fpscale=f",scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2"
    fpscale+=f",setsar=1,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=0x050C16,format=yuv420p"
    rows=[f"[{i}:v:0]{trims[i]}{fpscale}[v{i}]" for i in (0,1)]
    chain=["[v0][v1]hstack=inputs=2:shortest=1",
           f"pad={width}:{head+h+foot}:0:{head}:color=0x{bg}"]
    def rect(x,y,dx,dy,col,when=''):
        chain.append(f"drawbox=x={x}:y={y}:w={dx}:h={dy}:color=0x{col}:t=fill"+when)
    font_path=pick_font(labels,font)
    shutil.copyfile(font_path,tmp/'localfont')
    def title(value,x,y,sz,col='F0F6FF',when='',expand=False):
        name=f"field{len(chain)}.txt"
        (tmp/name).write_text(value,encoding="utf-8")
        mode='normal' if expand else 'none'
        chain.append(f"drawtext=fontfile=localfont:textfile={name}:expansion={mode}:"
                     f"fontsize={sz}:fontcolor=0x{col}:x={x}:y={y}-text_h/2"+when)
    pad=w//38
    after=f":enable='gte(n,{lead})'"
    pre=f":enable='lt(n,{lead})'"
    for i,(role,col) in enumerate((("ORIGINAL",a),("PROBE" if defense else "GHOST",b))):
        x=i*w
        rect(x,head-4,w,4,col)
        title(role,x+pad,head//2,w//32,col)
        if labels[i]:
            title(labels[i],x+w//4,head//4 if ends else head//2,w//48)
        if ends:
            stop=ends[i]
            cy=head*2//3 if labels[i] else head//2
            end=timing['core_ends'][i] if timing else stop
            if timing and min(lead,end)>0:
                title('LEAD-IN',x+w//4,cy,w//45,'B7CDE2',f":enable='lt(n,{min(lead,end)})'")
            if end>lead:
                active=f":enable='between(n,{lead},{end-1})'"
                title('FRAME  %{eif:n-'+str(lead)+'+1:d:03} / '+str(end-lead),
                      x+w//4,cy,w//45,col,active,True)
            if end<stop:
                post=f":enable='between(n,{end},{stop-1})'"
                title('POST',x+w//4,cy,w//43,'FADF91',post)
            if stop<total:
                held=f":enable='gte(n,{stop})'"
                rect(x+w//4-w//88,cy-w//51,w//5,2*(w//51),'9B2A3F',held)
                title('HOLD' if timing else f'HOLD   {stop-lead} F',x+w//4,cy,w//43,'FFFFFF',held)
        if outcomes:
            title(outcomes[i],f'{x+w-pad}-text_w',head//2,w//53,'D5E4F2')
    yy=head+h+foot//2
    title(caption,pad,yy,w//47,'D5E4F2')
    # Prefix and branch indicators use the same output clock as the image streams.
    stages=[('LEAD-IN',pre,'B7CDE2'),('BRANCH',after,b)]
    if timing and max(timing['core_ends'])<total:
        end=max(timing['core_ends'])
        stages[1]=('BRANCH',f":enable='between(n,{lead},{end-1})'",b)
        stages.append(('POST',f":enable='gte(n,{end})'",'FADF91'))
    for idx,(name,when,col) in enumerate(stages):
        title(name,f'{w}-text_w/2',yy,w//34,col,when)
        clock=('T  -%{eif:'+str(lead)+'-n:d:03} F' if idx==0
               else 'T  +%{eif:n-'+str(lead)+':d:03} F')
        title(clock,f'{width-pad}-text_w',yy,w//35,col,when,True)
    length=width-2*pad
    mark=pad+round((length-4)*lead/max(total-1,1))
    y0=head+h+foot-12
    rect(pad,y0,length,4,'3D536A')
    if mark>pad:
        rect(pad,y0,mark-pad,4,a)
    rect(mark,y0-4,4,12,b)
    if diff is not None:
        at=pad+round((length-4)*diff[0]/max(total-1,1))
        rect(at,y0-4,4,12,'F0F6FF')
        marker=f'FIRST DIFF   F{diff[1]}' if timing else f'FIRST DIFF   +{diff[1]} F'
        title(marker,w+w//5,yy,w//45,'E0E9F4')
    title('|',f'{pad}+({length}-text_w)*n/{max(1,total-1)}',y0+2,w//44,'FFFFFF')
    rows.append(','.join(chain)+'[out]')
    (tmp/'filters.txt').write_text(';\n'.join(rows),encoding='utf-8')


def render(job,dest,width=960,font=None):
    require(480<=width<=1920 and width%32==0,"panel width must be a multiple of 32 in 480..1920")
    key=text_id(job['id'])
    dest=Path(dest).absolute()
    require(dest.suffix.lower()=='.mp4' and not dest.exists(),"use a new .mp4 output")
    src=[Source.open(job[k]) for k in ('original','ghost')]
    require(src[0].path!=src[1].path,"two distinct sources required")
    rate=min(GAME,src[0].rate,src[1].rate)
    lead=time_frames(job['lead'],rate)
    branch=time_frames(job['duration'],rate)
    total=lead+branch
    require(1<=branch and total<=MAX_CLIP,"empty or excessive clip")
    ends=None
    diff=None
    timing=None
    labels=[label(job.get(k+'_label','')) for k in ('original','ghost')]
    results=[]
    defense=False
    caption=key[:24]
    if 'result' in job:
        point=job['result']
        run=representative(point)
        require(branch==nearest(checked_int(run['length'],1,MAX_CLIP)*rate/GAME),
                "branch duration differs from result window")
        if 'context' in job:
            require(job.get('verified') and all(s.images for s in src),"context requires a verified BMP pair")
            timing=context_timing(run,job['context'])
            lead,total,ends=timing['branch'],timing['frames'],timing['ends']
            require(lead<total<=MAX_CLIP,"empty or excessive context")
            if run.get('first') is not None:
                diff=(lead,checked_int(point['frame'],1,14400)+run['first'])
        elif 'original_length' in run:
            counts=capture_lengths(run)
            ends=[lead+nearest(n*rate/GAME) for n in counts]
            total=max(ends)
            require(min(ends)>lead and total<=MAX_CLIP,"empty or excessive capture")
            if run.get('first') is not None:
                offset=checked_int(run['first'],0,counts[1]-1)
                diff=(min(total-1,lead+nearest(offset*rate/GAME)),offset)
        for who in ('original','ghost'):
            val=run[who]
            dealt=checked_int(val['dealt'],-999999,999999)
            taken=checked_int(val['taken'],-999999,999999)
            results.append(('CORE    ' if timing else '')+f'DEALT {dealt}    TAKEN {taken}')
        caption=text_id(point['id'])[:24]
        if job.get('side'):
            caption+=f"   P{job['side']}"
        defense=bool(point.get('defense'))
        if defense:
            cmd=str(run.get('command','')).replace('→','>')
            require(re.fullmatch('[1-9A-D>]{1,16}',cmd),'invalid probe command')
            offset=checked_int(run['offset'],-180,180)
            caption+=f'    {cmd}  {offset:+d}F'
        elif not job.get('demo'):
            caption+='    SEED '+str(checked_int(run['seed'],0,2**32-1))
        if job.get('demo'):caption+='    DEMO'
    args=[];trims=[];details={}
    for i,(s,k) in enumerate(zip(src,('original','ghost'))):
        stop=ends[i] if ends else total
        if timing and not stop:
            # The original take already finished before the retained prefix.
            # Clone its actual last image from t=0 and show HOLD throughout.
            opts,expr,fields=s.input(job['frame_counts'][k]-1,0,1,rate,hold=total-1)
            fields.update(frames=0,held_frames=total)
        else:
            anchor=timing['trim']+lead if timing else job[k+'_anchor']
            opts,expr,fields=s.input(anchor,lead,stop,rate,hold=total-stop)
        args.extend(opts);trims.append(expr);details[k]=fields
    dest.parent.mkdir(exist_ok=True,parents=True)
    with tempfile.TemporaryDirectory(prefix='bb-video-',dir=dest.parent) as folder:
        tmp=Path(folder)
        graph(tmp,trims,lead,total,width,labels,results,caption,font,ends,diff,defense,timing)
        video=tmp/'out.mp4'
        cmd=['ffmpeg','-hide_banner','-v','error','-xerror','-nostdin','-n',
             '-filter_complex_threads','2',*args,
             '-filter_complex',(tmp/'filters.txt').read_text(encoding='utf-8'),
             '-map','[out]','-an','-sn','-dn','-map_metadata','-1','-map_chapters','-1',
             '-c:v','libx264','-threads','3','-preset','veryfast','-crf','17',
             '-pix_fmt','yuv420p','-fps_mode','cfr','-r',str(rate),'-progress','pipe:1',
             '-enc_time_base',str(rate.denominator)+':'+str(rate.numerator),
             '-movflags','+faststart',str(video)]
        # Some muxers infer an incorrect final-frame duration with passthrough.
        # Give libx264 a CFR clock but fail closed on any FFmpeg frame synthesis.
        status=exec_cmd(cmd,cwd=tmp).decode('ascii','replace').splitlines()
        progress=dict(line.split("=",1) for line in status if "=" in line)
        require(progress.get("dup_frames")=="0" and progress.get("drop_frames")=="0"
                and progress.get("progress")=="end","encoder duplicated or dropped frames")
        streams=probe(video,'-count_frames','-show_streams')['streams']
        require(len(streams)==1 and streams[0]['codec_type']=='video' and
                int(streams[0]['nb_read_frames'])==total and
                Fraction(streams[0]['avg_frame_rate'])==rate,
                "rendered frame count, frame rate or stream mismatch")
        # Create only if vacant. File copy fallback for filesystems without hard links.
        try:
            os.link(video,dest)
        except FileExistsError:
            raise
        except OSError:
            with video.open('rb') as inp, dest.open('xb') as out:
                shutil.copyfileobj(inp,out)
    if timing:
        details.update(context=job['context'],timing=timing)
    return dict(id=key,file=dest.name,**details,fps=str(rate),frames=total,
                branch_frame=lead,branch_seconds=float(lead/rate),
                inputs_checked=bool(job.get("verified")),audio=False)


def main(argv=None):
    ap=argparse.ArgumentParser(description=__doc__)
    common=argparse.ArgumentParser(add_help=False)
    common.add_argument('--panel-width',type=int,default=960)
    common.add_argument('--font',type=Path)
    cmds=ap.add_subparsers(dest='mode',required=True)
    a=cmds.add_parser('capture',parents=[common])
    a.add_argument('result',type=Path);a.add_argument('captures',type=Path)
    a.add_argument('out',type=Path);a.add_argument('--only')
    b=cmds.add_parser('batch',parents=[common])
    b.add_argument('manifest',type=Path);b.add_argument('out',type=Path)
    p=cmds.add_parser('pair',parents=[common])
    p.add_argument('original',type=Path);p.add_argument('ghost',type=Path);p.add_argument('out',type=Path)
    p.add_argument('--id',default='Review')
    for k in ('original','ghost'):
        p.add_argument('--'+k+'-anchor',required=True)
        p.add_argument('--'+k+'-label',default='')
    p.add_argument('--lead',default='0f');p.add_argument('--duration',required=True)
    args=ap.parse_args(argv)
    if args.mode=='capture':
        jobs=capture_jobs(json.loads(small_text(args.result,REPORT_BYTES)),args.captures,args.only)
    elif args.mode=='batch':
        jobs=batch_jobs(args.manifest)
    else:
        jobs=[vars(args)]
    require(len({text_id(j['id']).casefold() for j in jobs})==len(jobs),"duplicate output ID")
    dest=[args.out if args.mode=='pair' else args.out/(j['id']+'.mp4') for j in jobs]
    require(all(not d.exists() for d in dest),"output file already exists")
    results=[]
    for job,path in zip(jobs,dest):
        results.append(render(job,path,args.panel_width,args.font))
    print(json.dumps(results,indent=2,ensure_ascii=False))


if __name__=="__main__":
    try:
        main()
    except (KeyError,IndexError,TypeError,ValueError,OSError,ZeroDivisionError,AttributeError) as exc:
        print(f"Comparison not completed. {exc}",file=sys.stderr)
        sys.exit(2)
