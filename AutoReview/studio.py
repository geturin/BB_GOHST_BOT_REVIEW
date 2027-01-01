"""Local control panel. No remote content, external service or game-window automation."""
from __future__ import annotations
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from datetime import datetime
import os, sys, ctypes, json, time, re, threading, subprocess, secrets, shutil, configparser, webbrowser
from base64 import b64encode

import hardware, replay_library, hashlib, online_db, zipfile
import coexist, coexist_models
import raw_inputs, install_im, run_review as files, scoring, selection
from characters import CHARACTERS

ROOT=Path(__file__).resolve().parent
DLL=ROOT.parent/'dinput8.dll'
STORE=ROOT/'reviews'
CONFIG=ROOT/'location.json'
NATIVE=os.name=='nt'
if (ROOT/'runtime'/'ffmpeg').is_dir():
    os.environ['PATH']=str(ROOT/'runtime'/'ffmpeg')+os.pathsep+os.environ.get('PATH','')

def discover():
    try:
        saved=Path(json.loads(files._read(CONFIG,8192))['game'])
        if saved.is_absolute() and (saved/'BBCF.exe').is_file():return saved
    except (OSError,ValueError,KeyError,TypeError):pass
    if not NATIVE:return None
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,r'Software\Valve\Steam') as key:
            steam=Path(winreg.QueryValueEx(key,'SteamPath')[0])
        libs=[steam]
        vdf=steam/'steamapps'/'libraryfolders.vdf'
        if vdf.is_file():
            libs.extend(Path(x.replace('\\\\','\\')) for x in re.findall(r'"path"\s*"([^"]+)"',vdf.read_text(encoding='utf-8',errors='ignore')))
        for lib in libs:
            acf=lib/'steamapps'/'appmanifest_586140.acf'
            if acf.is_file():
                name=re.search(r'"installdir"\s*"([^"]+)"',acf.read_text(encoding='utf-8',errors='ignore'))
                if name and Path(name[1]).name==name[1]:
                    game=lib/'steamapps'/'common'/name[1]
                    if (game/'BBCF.exe').is_file():return game
    except OSError:pass
    return None

def pick(kind):
    """Native filename dialog, so the web client never needs file system access."""
    if not NATIVE:raise ValueError('请在 Windows 启动工作台')
    from ctypes import wintypes as w
    P=ctypes.c_void_p
    class OFN(ctypes.Structure):
        _fields_=[('size',w.DWORD),('owner',w.HWND),('instance',P),('filter',w.LPCWSTR),
          ('custom',P),('nc',w.DWORD),('index',w.DWORD),('file',P),('max',w.DWORD),
          ('titleBuf',P),('nt',w.DWORD),('initial',w.LPCWSTR),('title',w.LPCWSTR),
          ('flags',w.DWORD),('offset',w.WORD),('extoffset',w.WORD),('ext',w.LPCWSTR),
          ('data',P),('hook',P),('template',P),('extra',P),('reserved',w.DWORD),('flags2',w.DWORD)]
    path=ctypes.create_unicode_buffer(32768)
    titles={'backup':'选择本机 BBCF.exe 的备份文件','game':'选择安装目录中的 BBCF.exe','replay':'选择要复盘的 .dat','library':'在训练录像目录中选一份 .dat，工具会查找同一文件夹中的录像'}
    title=titles[kind]
    arg=OFN();arg.size=ctypes.sizeof(OFN);arg.index=1
    arg.file=ctypes.addressof(path);arg.max=len(path);arg.title=title
    arg.filter='BlazBlue Centralfiction\0BBCF.exe\0\0' if kind=='game' else 'BBCF Replay (*.dat)\0*.dat\0\0'
    if kind=='backup':
        arg.filter='BBCF.exe 备份\0*.exe;*.backup;*.bak;*.old;*.orig;*.bbcfim-old\0所有文件\0*.*\0\0'
    arg.flags=0x80000|0x1000|0x800|0x8|0x4
    api=ctypes.windll.comdlg32
    if not api.GetOpenFileNameW(ctypes.byref(arg)):
        err=api.CommDlgExtendedError()
        if err:raise OSError(f'系统文件选择器错误 {err}')
        return None
    selected=files._regular(Path(path.value))
    if kind=='game' and selected.name.lower()!='bbcf.exe':raise ValueError('请选择原版 BBCF.exe')
    return selected

def included_counts():
    rows=[]
    try:
        with zipfile.ZipFile(ROOT/'BBCF-IM-Train-212.zip') as archive:
            for code in ('911000','911001'):
                counts=[0]*36
                for item in archive.read('im-staging/BBCF_IM/ReplayAI/Bots/'+code+'_0/list.txt').decode('ascii').splitlines():
                    _,seat,_,p1,p2=item.split()
                    counts[int(p2 if int(seat)==0 else p1)]+=1
                rows.append(counts)
    except (OSError,IndexError,ValueError,KeyError,zipfile.BadZipFile):return []
    return rows


def list_models(game, *, browse=False):
    result=[]
    root=game/'BBCF_IM'/'ReplayAI'/'Bots'
    if not root.is_dir():return result
    for item in sorted(root.iterdir()):
        m=re.fullmatch(r'([1-9][0-9]{0,17})_([0-9]{1,2})(?:_v([1-9][0-9]?))?',item.name)
        if not m or int(m[1])>=1<<58 or int(m[2])>=len(CHARACTERS) or int(m[3] or 0)>60:continue
        try:
            for part in ('model.bin','frames.bin'):
                if files._regular(item/part).stat().st_size<=0:raise ValueError
            ini=configparser.ConfigParser(interpolation=None)
            ini.read_string(files._read(item/'bot.ini',65536).decode('utf-8-sig'))
            meta=ini['Bot'];idx=int(m[2])
            if meta.getint('Character')!=idx or meta.getint('SteamId')!=int(m[1]):continue
            # Old bots have no sidecar. Verify every actual recording header even if a sidecar exists.
            with files._regular(item/'frames.bin').open('rb') as stream:
                recordings=files.reader._index(stream,None)
                if sum(files.reader._HEADER.size+r[2] for r in recordings)!=stream.tell():continue
            rivals={r[5] for r in recordings}
            if not rivals or not rivals.issubset(range(36)):continue
            versus=next(iter(rivals)) if len(rivals)==1 else None
            if not browse and (versus is None or len(recordings)<5):continue
            if (item/'review-opponent.txt').exists() and int(files._read(item/'review-opponent.txt',64))!=versus:continue
            result.append(dict(key=item.name,versus=versus,name=' '.join(meta.get('Name','').split())[:48] or item.name,
                char=idx,role=CHARACTERS[idx],count=len(recordings)))
        except (OSError,ValueError,KeyError,configparser.Error):pass
    return result

def book_list(game, runtime, installed, models):
    """Mixed-matchup and original IM collections can be inspected but never dispatched."""
    books=[]
    for root,original in ((runtime,False),(game,True)):
        if not root or (not original and not installed) or (original and installed and game==runtime):continue
        for model in list_models(root,browse=True):
            key=model['key']
            folder=root/'BBCF_IM'/'ReplayAI'/'Bots'/key
            similarity=None
            if (folder/'scorecard.txt').is_file():
                import route_training
                try:similarity=round(route_training._validate_score(folder/'scorecard.txt'),1)
                except (ValueError,OSError,IndexError):pass
            books.append(dict(**model,similarity=similarity,book=('im:' if original else '')+key,original=original,
                playable=not original and model in models,scorer=(folder/'routescore.bin').is_file(),
                edges=(folder/'stepedges.tsv').is_file(),scorecard=(folder/'scorecard.txt').is_file()))
    return books


def describe(path):
    q=raw_inputs.read(path)
    if path.stat().st_size!=65536 or len(q.rounds)>5:raise ValueError('请选择完整的 64 KiB 常规录像，最多 5 回合')
    return dict(name=path.name,core=online_db.match_key(q).hex(),chars=list(q.chars),roles=[CHARACTERS[i] for i in q.chars],
                rounds=list(map(len,q.rounds)),technical=[not(f&2) for f in q.flags],key=scoring.identity(q))

def sources(folder,*,by_pair=False,exclude_key=None):
    from collections import Counter
    import replay_meta
    count=Counter();seen=set()
    for f in folder.iterdir():
        if f.suffix.lower()!='.dat':continue
        try:
            raw=files._read(f,65536)
            if len(raw)!=65536 or any(raw[0x3b4:0x3b8]+raw[0x420:0x424]):continue
            q=raw_inputs.decode(raw)
            if not (q.netplay and len(q.rounds)<=5 and len(set(q.players))==2 and
                    all(map(replay_meta._account,q.players))):continue
            identity=online_db.match_key(q).hex()
            if identity in seen or identity==exclude_key:continue
            seen.add(identity)
            for side,(player,char,flags) in enumerate(zip(q.players,q.chars,q.flags)):
                if not flags&2 and max(q.chars)<len(CHARACTERS):
                    count[(player,char,q.chars[1-side]) if by_pair else (player,char)]+=1
        except (OSError,ValueError):continue
    if by_pair:
        return [(str(p),c,CHARACTERS[c],n,o) for (p,c,o),n in count.most_common() if n>=5]
    return [(str(player),char,CHARACTERS[char],n) for (player,char),n in count.most_common() if n>=5]

def best_report(out):
    for name in ('with-video.html','partial-2.html','partial-1.html','report.html'):
        if (out/name).is_file():return files._regular(out/name)
    raise ValueError('未找到报告文件')


def report_status(out):
    import render
    out=files._local(out)
    report=json.loads(files._read(out/'report.json',64<<20))
    if report.get('demo') is not False:raise ValueError('演示报告不用于游戏录制')
    ready={path.stem:path for path in render.completed(out,report)}
    index=selection.catalog(report)
    return report,index,ready


def playback_page(out,report,index,ready):
    """Build a current view, without writing to a legacy report or its video receipts."""
    import viewer
    page=dict(report,catalog=index,changes=selection.changes(out,report,index),**selection.video_data(report,list(ready.values())))
    fingerprint=hashlib.sha256((ROOT/'timeline.html').read_bytes())
    fingerprint.update(json.dumps(page,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode())
    view=out/('review-1.5-'+fingerprint.hexdigest()[:20]+'.html')
    if not os.path.lexists(view):viewer.render(page,view)
    return files._regular(view)


def video_catalog(out):
    import compare_video,render
    report,index,ready=report_status(out)
    items=[]
    for p in selection.ranked(report):
        ident=p['id']
        frames=sum(compare_video.capture_lengths(compare_video.representative(p)))
        lead,tail_a,tail_b=selection.context_lengths(report,p)
        frames+=2*lead+tail_a+tail_b
        items.append(dict(**index['items'][ident],id=ident,kind=p.get('kind',''),score=p['score'],
                          video=ident in ready,context=ident in ready and render.is_context(ready[ident]),bytes=frames*(1280*720*4+4096)))
    return dict(key=out.name,items=items,recommended=index['recommended'],
                changes=selection.changes(out,report,index))


def histories():
    if not STORE.exists():return []
    rows=[]
    for d in sorted(STORE.glob('review-*'),reverse=True):
        if not selection.FOLDER.fullmatch(d.name):continue
        try:
            if not (d/'report.html').is_file():continue
            report,index,ready=report_status(d)
            when=datetime.strptime(d.name,'review-%Y%m%d-%H%M%S-%f')
            scope=selection.scope_for(report)
            targets=selection.target_ids(index,scope)
            done=len(set(ready).intersection(targets))
            incomplete=done<len(targets)
            rows.append(dict(key=d.name,probe=bool(report.get('probe')),time=when.strftime('%Y.%m.%d  %H:%M'),match=report['matchup'],
              side=report['side'],bot=str(report['bot']),count=len(report['points']),video=len(ready),
              scope=scope,unique=len(selection.target_ids(index)),smartDone=len(set(ready).intersection(index['recommended'])),
              resume=incomplete and any(d.glob('capture-*.txt')),incomplete=incomplete,done=done,expected=len(targets)))
        except (OSError,ValueError,KeyError,TypeError,AttributeError,IndexError):pass
    return rows

def open_file(path):
    if NATIVE:os.startfile(str(files._local(path)))

def need_closed():
    if not NATIVE:return
    import ctypes.wintypes as w
    class Entry(ctypes.Structure):
        _fields_=[('size',w.DWORD),('cnt',w.DWORD),('pid',w.DWORD),('heap',ctypes.c_size_t),
            ('module',w.DWORD),('threads',w.DWORD),('ppid',w.DWORD),('priority',w.LONG),('flags',w.DWORD),('name',w.WCHAR*260)]
    api=ctypes.windll.kernel32;api.CreateToolhelp32Snapshot.restype=w.HANDLE
    h=api.CreateToolhelp32Snapshot(2,0)
    if h in (None,ctypes.c_void_p(-1).value):raise OSError('无法检查游戏状态')
    try:
        ent=Entry();ent.size=ctypes.sizeof(ent)
        ok=api.Process32FirstW(w.HANDLE(h),ctypes.byref(ent))
        while ok:
            if ent.name.casefold() in ('bbcf.exe','bbcf_im_4gb.exe','bbcf_autoreview_4gb.exe'):
                raise ValueError('请先退出正在运行的 BBCF，再开始任务。')
            ok=api.Process32NextW(w.HANDLE(h),ctypes.byref(ent))
    finally:api.CloseHandle(w.HANDLE(h))

def ghost_cmd(game,src,folder=None,exclude=None,consent=False,device='cpu',gpu_index=0):
    args=['ghost_setup.py',str(game),'--run']
    if device not in hardware.SIZES:raise ValueError('设备选择无效')
    args+=['--device',device]
    if device!='cpu':args+=['--gpu-index',str(gpu_index)]
    if consent:args+=['--install-cpu' if device=='cpu' else '--install-gpu']
    if src in ('911000','911001'):args+=['--source',src]
    else:
        if not folder:raise ValueError('请先选择训练录像文件夹')
        player,idx=src.split('_')
        if (player,int(idx)) not in [(p,c) for p,c,_,_ in sources(folder)]:raise ValueError('无法匹配该选手的录像')
        args+=['--replays',str(folder),'--player',player,'--character',idx]
    if exclude:args+=['--exclude',str(exclude)]
    return args

def export_again(game,out,*,recover_only=False,ids=None):
    import render,viewer
    out=files._local(out)
    report,index,ready=report_status(out)
    raw=list(out.glob('L????????????????.dat'))
    if len(raw)!=1 or not report.get('points'):raise ValueError('缺少原始录像或有效复盘点')
    default=selection.target_ids(index,selection.scope_for(report))
    requested=render._targets(report,ids if ids is not None else default)
    print(f'本次选择 {len(requested)} 处，报告共 {len(index["items"])} 处，已有 {len(ready)} 段通过校验。',flush=True)

    def publish():
        clips={p.stem:p for p in render.completed(out,report)}
        if not clips:return
        # Earlier launchers expect these aliases. The active viewer always
        # includes all verified clips, including those added after completion.
        done=set(default)<=set(clips)
        alias=out/('with-video.html' if done else f'partial-{len(clips)}.html')
        page=playback_page(out,report,index,clips)
        if not os.path.lexists(alias):
            with alias.open('xb') as target, page.open('rb') as source:
                shutil.copyfileobj(source,target)
        print(f'已核验 {len(clips)} 段视频，全部标记 {len(index["items"])} 处。'
              f'本次已完成 {len(set(requested).intersection(clips))}/{len(requested)} 处。',flush=True)
    try:
        explicit=[k for k in requested if ids is not None and k in ready and not render.is_context(ready[k])]
        render.run(game,out,report,raw[0].name,recover_only=recover_only,ids=requested,
                   context=not recover_only,force_ids=explicit)
    except (OSError,ValueError,subprocess.SubprocessError):
        publish()
        raise
    publish()


def studio_html(mode='live'):
    page=(ROOT/'studio.html').read_text('utf-8')
    return page.replace('/*IMAGE*/',b64encode((ROOT/'stick.webp').read_bytes()).decode()).replace('/*MODE*/',mode)

class Studio:
    def __init__(self):
        self.hardware=hardware.choice(hardware.query())
        self.book=None;self.books=[];self.directory=self.matches=self.local_matches=None;self.catalog={};self.included=included_counts()
        self.build_hash=hashlib.sha256(files._read(DLL,96<<20)).hexdigest() if DLL.is_file() else ''
        self.game=coexist.original_root(discover());self.backup=None;self.replay=self.library=None;self.choices=[];self.selected=None
        self.job=dict(running=False,log=[],title='',error='',result='',id='')
        self.lock=threading.RLock();self.touch=time.monotonic()
        self.refresh()
    def refresh(self):
        self.check=coexist.inspect(self.game,self.backup) if self.game else dict(status='missing',message='请选择 BBCF.exe')
        self.runtime=Path(self.check['runtime']) if self.game else None
        if self.check.get('installed') and self.check.get('isolated'):
            try:self.check['importable']=len(coexist_models.candidates(self.game,self.runtime))
            except (OSError,ValueError):pass
        self.check['outdated']=bool(self.check.get('installed') and self.build_hash and self.build_hash!=self.check['sha256'])
        if self.check['outdated']:
            self.check['message']='复盘组件与当前工作台版本不同。退出游戏后可在此更新，保留原有模型、视频和报告。'
        if self.library:
            self.choices=sources(self.library,by_pair=True,exclude_key=(self.selected or {}).get('core'))
        self.collections=replay_library.saved((self.selected or {}).get('core'))
        self.models=list_models(self.runtime) if self.game and self.check.get('installed') else []
        self.books=book_list(self.game,self.runtime,self.check.get('installed'),self.models)
        if self.book and not any(self.book.bot==self.book_path(m) for m in self.books):self.book=None
        self.trainers=[]
        if self.check.get('installed'):
            import ghost_setup
            for dev,_ in self.hardware['devices']:
                try:
                    if ghost_setup.tools_ready(self.runtime/'BBCF_IM'/'ReplayAI',dev):self.trainers.append(dev)
                except (ValueError,OSError):pass
        self.history=histories()
    def remember(self):
        if os.path.lexists(CONFIG):files._regular(CONFIG)
        CONFIG.write_text(json.dumps(dict(game=str(self.game))),'utf8')
    def snapshot(self):
        return dict(**self.hardware,books=self.books,characters=CHARACTERS,included=self.included,has_fixture=(ROOT/"sample.dat").is_file(),collections=self.collections,directory=self.directory,matches=self.matches,local_matches=self.local_matches,trainers=self.trainers,game=str(self.game or ''),check=self.check,replay=self.selected,models=self.models,
                sources=self.choices,library=self.library.name if self.library else '',job=self.job,
                history=self.history,video=bool(shutil.which('ffmpeg') and shutil.which('ffprobe')))
    def pairing(self,body):
        if not self.selected:return None
        side=body.get('side')
        if type(side) is not int or side not in (1,2) or not self.selected['technical'][side-1]:
            raise ValueError('请选择复盘录像中可接管的一侧')
        return self.selected['chars'][side-1],self.selected['chars'][2-side]
    def online(self,body):
        pair=self.pairing(body)
        current=body if body['action']=='search' else self.directory or {}
        if current.get('opponent') not in range(36):
            raise ValueError('请指定对手角色，只支持单一对局组合')
        if pair and pair!=(current.get('character'),current.get('opponent')):
            raise ValueError('对局组合或接管侧已变化，请按当前对局重新查找选手')
        is_search=body['action']=='search'
        if is_search:
            self.directory=self.matches=None
            self.catalog.clear()
        self.job=dict(running=True,title='查询 BB IM 选手' if is_search else '筛选对局' if body['action']=='matches' else '下载 BB IM 录像',
                      log=[],result='',id=secrets.token_hex(6),error='',kind=body['action'])
        def log(message):
            with self.lock:self.job['log']=(self.job['log']+[str(message)[:600]])[-60:]
        def work():
            try:
                if is_search:
                    log('正在访问 BB IM 公开录像库…')
                    rows=replay_library.search(body)
                    with self.lock:self.directory=rows
                    log('当前页有 '+str(len(rows['players']))+' 名选手。')
                elif body['action']=='matches':
                    log('正在读取该选手的对局…')
                    rows=replay_library.browse(self.directory,body,self.catalog)
                    with self.lock:self.matches=rows
                    log('本页 '+str(len(rows['rows']))+' 场可选录像。')
                else:
                    exclude=files._read(self.replay,65536) if self.replay else None
                    if self.replay and online_db.match_key(raw_inputs.decode(exclude)).hex()!=self.selected['core']:
                        raise ValueError('待复盘文件已经变化，请重新选择')
                    row=replay_library.download(self.directory,body,log,self.catalog,exclude)
                    with self.lock:
                        self.collections=replay_library.saved((self.selected or {}).get('core'))
                        self.job['collection']=row['key']
                        self.local_matches=replay_library.contents(row['key'])
                    log(f"已保存 {row['name']} 的 {row['count']} 场 {row['role']} 录像。"+
                        f"可用 {row['usable']} 场，达到 {row['minimum']} 场下限。")
            except Exception as e:
                with self.lock:self.job['error']=str(e)[:600]
            finally:
                with self.lock:
                    self.job['running']=False;self.touch=time.monotonic()
        threading.Thread(target=work,daemon=False).start()
    def run(self,label,args,out=None):
        kind={'combo_probe.py':'combo_probe','route_training.py':'routes'}.get(args[0],'')
        self.job=dict(running=True,title=label,log=[],result='',id=secrets.token_hex(6),error='',kind=kind)
        def work():
            try:
                proc=subprocess.Popen([sys.executable,'-B','-X','utf8','-u',*map(str,args)],cwd=ROOT,
                  stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,encoding='utf8',errors='replace',
                  stdin=subprocess.DEVNULL,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                for line in proc.stdout:
                    with self.lock:self.job['log']=(self.job['log']+[line.rstrip()[:700]])[-60:]
                proc.stdout.close()
                if proc.wait():raise ValueError(self.job['log'][-1] if self.job['log'] else '任务未完成，请检查设置')
                if out:
                    issue=out/'export-error.txt'
                    if args[0] in ('scan.py','combo_probe.py') and issue.exists() and not (out/'with-video.html').is_file():
                        self.job['error']='报告已生成，导出遇到问题。'+issue.read_text('utf-8')[:360]
                    self.job['result']=out.name
            except Exception as e:
                self.job['error']=str(e)
                if out and (out/'report.html').is_file():self.job['result']=out.name
            finally:
                with self.lock:
                    try:
                        self.refresh()
                        if self.book and kind:self.book.refresh(STORE)
                    except Exception as e:self.job['error']=str(e)
                    self.job['running']=False;self.touch=time.monotonic()
        threading.Thread(target=work,daemon=False).start()
    def book_path(self,model):
        return (self.game if model['original'] else self.runtime)/'BBCF_IM'/'ReplayAI'/'Bots'/model['key']

    def combo_model(self,body):
        model=next((m for m in self.books if m['book']==body.get('book')),None)
        files._require(model is not None,'请重新选择有效的本地模型')
        return model

    def read_book(self,model):
        import combo_studio
        path=self.book_path(model)
        self.job=dict(running=True,title='提取连段',log=[],result='',id=secrets.token_hex(6),
                      error='',kind='combo_read',book=model['book'])
        self.book=None
        def log(message):
            with self.lock:self.job['log']=(self.job['log']+[str(message)[:600]])[-60:]
        def work():
            try:
                log('正在按回合读取原始训练记录…')
                book=combo_studio.Library(path,STORE,log)
                log(f"已读取 {book.data['games']} 场录像，找到 {len(book.data['routes'])} 条路线，含单击与尝试。")
                with self.lock:self.book=book
            except Exception as exc:
                with self.lock:self.job['error']=str(exc)[:600]
            finally:
                with self.lock:self.job['running']=False;self.touch=time.monotonic()
        threading.Thread(target=work,daemon=False).start()

    def ask(self,body):
        action=body.get('action')
        if action=='state':return
        if self.job['running']:raise ValueError('任务运行中，请等待完成')
        if action in ('search','download','matches','pick_download'):self.online(dict(body));return
        if action=='local_matches':self.local_matches=replay_library.contents(body['key']);return
        if action=='load_saved':
            f=replay_library.downloaded_file(body['key'],body['name'])
            self.selected=describe(f);self.replay=f;self.refresh();return
        if action=='collection_folder':
            row=replay_library.get(body['key'])
            open_file(replay_library.ROOT/row['key']);return
        if action=='combo_read':self.read_book(self.combo_model(body));return
        if action=='combo_page':
            model=self.combo_model(body)
            files._require(self.book is not None,'请先读取连段库')
            self.book.check(self.book_path(model))
            return self.book.page(body)
        if action=='refresh':self.refresh();return
        if action=='demo':open_file(ROOT/'demo.html');return
        if action=='quit':return
        if action=='clear_replay':
            self.replay=self.selected=None;self.refresh();return
        if action=='fixture':
            f=files._regular(ROOT/'sample.dat')
            self.selected=describe(f);self.replay=f;self.refresh()
            return
        if action=='use_current':
            self.backup=None;self.refresh();return
        if action=='backup':
            if not self.game or not self.check.get('need_backup'):raise ValueError('无需选择 EXE 备份')
            f=pick(action)
            if f:
                if f.samefile(self.game/install_im.ORIGINAL):
                    self.backup=None;self.refresh();return
                preview=coexist.inspect(self.game,f)
                files._require(preview.get('can_local') or preview.get('can_install'),preview['message'])
                self.backup=f;self.refresh()
            return
        if action in ('game','replay','library'):
            f=pick(action)
            if not f:return
            if action=='game':
                self.game=coexist.original_root(f.parent);self.backup=None;self.refresh()
                if self.check.get('compatible'):self.remember()
            if action=='replay':
                self.selected=describe(f);self.replay=f;self.refresh()
            if action=='library':
                self.choices=sources(f.parent,by_pair=True,exclude_key=(self.selected or {}).get('core'));self.library=f.parent
                if not self.choices:raise ValueError('未找到同一选手、同一对局组合的至少 5 场联网录像')
            return
        if action in ('open','folder','export','recover','catalog','record'):
            if body.get('key') not in {h['key'] for h in self.history}:raise ValueError('没有这份复盘')
            out=files._local(STORE/body['key'])
            if action=='folder':open_file(out);return
            if action=='catalog':return video_catalog(out)
            if action=='open':
                try:view=playback_page(out,*report_status(out))
                except (OSError,ValueError,KeyError,TypeError,IndexError):view=best_report(out)
                open_file(view);return
        if not self.game:raise ValueError('请先选择 BBCF.exe')
        game=self.runtime
        if action=='recover':
            self.run('恢复已录片段',['studio.py','--recover',game,out],out);return
        if action=='logs':
            folder=game/'BBCF_IM'
            open_file(folder if folder.is_dir() else game);return
        need_closed()
        if action=='install_local':
            fingerprint=body.get('fingerprint')
            files._require(self.check.get('can_local') and body.get('confirm') is True
                           and fingerprint and fingerprint==self.check.get('local_sha256'),
                           '请重新核对当前 EXE 并确认共存安装')
            coexist.install(self.game,DLL,self.backup,local_sha256=fingerprint)
            self.backup=None;self.refresh();self.remember();return
        if action in ('install','isolate','uninstall','upgrade','importbots'):
            if body.get('confirm') is not True:raise ValueError('请先确认本次操作')
            if action in ('install','isolate'):
                if action=='isolate' or self.check.get('isolated'):
                    files._require(self.check.get('can_isolate'),self.check['message'])
                    coexist.install(self.game,DLL,self.backup)
                    self.backup=None
                else:
                    files._require(self.check.get('can_install'),self.check['message'])
                    install_im.install(game,DLL)
                self.refresh();self.remember();return
            if action=='uninstall':
                files._require(self.check.get('can_uninstall'),self.check['message'])
                install_im.uninstall(game)
                self.refresh();return
        if self.check.get('isolated'):
            files._require(self.check.get('installed'),self.check['message'])
            coexist.verify(self.game,game)
        if action=='upgrade':
            install_im.upgrade(game,DLL);self.refresh();return
        if self.check.get('outdated'):raise ValueError('请先在安装与设置中更新复盘组件')
        exe=install_im.game_exe(game)
        if action=='importbots':
            files._require(self.check.get('isolated'),'请先安装共存版')
            coexist_models.import_all(self.game,game)
            self.refresh();return
        if action=='manual':
            env=files._env(1)
            for k in list(env):
                if k.startswith('BBCF_IM_WORKER'):env.pop(k)
            env.update(BBCF_IM_REVIEW_MANUAL='1')
            subprocess.Popen([str(exe)],cwd=game,env=env,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            return
        for suffix in ('BBCF_IM','BBCF_IM/ReplayAI','BBCF_IM/ReplayAI/Bots'):
            path=game/suffix;path.mkdir(exist_ok=True);files._local(path)
        if action=='train':
            device=body.get('device','cpu')
            if device not in dict(self.hardware['devices']):raise ValueError('当前电脑无法使用所选训练设备')
            src=body['source'];folder=self.library;row=None
            pair=self.pairing(body)
            if self.replay and describe(self.replay)!=self.selected:raise ValueError('复盘录像已变化，请重新选择')
            minimum=body.get('minimum',5);opponent=pair[1] if pair else -1
            if type(minimum) is not int or not 5<=minimum<=2000:raise ValueError('训练下限需在 5 到 2000 场之间')
            if src.startswith('db-'):
                row=replay_library.get(src,(self.selected or {}).get('core'))
                minimum=row['minimum'];opponent=row['opponent']
                if pair and pair!=(row['character'],opponent):raise ValueError('该录像组与当前对局或接管侧不一致')
                if row['usable']<minimum:raise ValueError(f"只有 {row['usable']} 场可用录像，未达到 {minimum} 场下限")
                folder=replay_library.ROOT/row['key']
                src=row['player']+'_'+str(row['character'])
            if opponent not in range(36):raise ValueError('请先选择复盘录像或指定对局的录像组')
            if pair and (0 if src in ('911000','911001') else int(src.split('_')[-1]))!=pair[0]:
                raise ValueError('训练选手的角色和接管侧不匹配')
            args=ghost_cmd(game,src,folder,self.replay,body.get('consent') is True,
                           device,(self.hardware['gpu'] or {}).get('index',0))
            args+=['--opponent',str(opponent),'--minimum',str(minimum)]
            if body.get('routes') is True:args.append('--routes')
            if row:args.append('--display-name='+row['name'])
            self.run('训练 Ghost',args);return
        if action in ('combo_probe','routes'):
            model=self.combo_model(body)
            files._require(model['playable'] and model['key'] in {m['key'] for m in list_models(game)},
                           '请使用复盘目录内的单一对局模型')
            if action=='routes':
                device=body.get('device')
                files._require(device in self.trainers,'请先安装所选的训练工具')
                cmd=['route_training.py','--game',game,'--bot',model['key'],'--device',device]
                if device!='cpu':cmd+=['--gpu-index',str((self.hardware['gpu'] or {}).get('index',0))]
                self.run('专项训练与评测',cmd);return
            files._require(self.book is not None,'请先读取连段库')
            self.book.check(self.book_path(model))
            sample=self.book.sample(body.get('sample'))
            files._require(sample['hits']>0 and sample['cached'],'需要首击命中且有原始缓存的样本')
            files._require(re.fullmatch(files.NAME,sample['file']),'录像缓存名无效')
            n=body.get('trials')
            files._require(type(n) is int and 1<=n<=9,'请选 1 到 9 次测试')
            STORE.mkdir(exist_ok=True);files._local(STORE)
            out=STORE/datetime.now().strftime('review-%Y%m%d-%H%M%S-%f')
            cmd=['combo_probe.py','--game',game,'--bot',model['key'],'--source',sample['file'],
                 '--round',str(sample['round']),'--frame',str(sample['frame']),'--out',out,'--trials',str(n),'--run']
            if body.get('video') is True:cmd.append('--video')
            self.run('连段复现测试',cmd,out);return
        if action=='record':
            import render
            report=json.loads(files._read(out/'report.json',64<<20))
            if not isinstance(body.get('ids'),list):raise ValueError('请勾选需要录制的点')
            ids=render._targets(report,body['ids'])
            self.run('选点录制',['studio.py','--record',game,out,','.join(ids)],out);return
        if action=='export':
            self.run('导出对比视频',['studio.py','--export',game,out],out);return
        if action!='scan':raise ValueError('无效操作')
        if not self.replay or describe(self.replay)!=self.selected:raise ValueError('请重新选择原录像')
        side=int(body['side']);bot=body['bot']
        if side not in (1,2) or not self.selected['technical'][side-1]:raise ValueError('请选择 Technical 操作的一侧')
        if not any(x['key']==bot and x['char']==self.selected['chars'][side-1] and x.get('versus')==self.selected['chars'][2-side] for x in list_models(game)):
            raise ValueError('请先选择与双方角色都匹配的单一对局 Ghost')
        scope=body.get('scope','unique')
        if scope not in selection.SCOPES:raise ValueError('无效的录制范围')
        depth=body.get('defense','standard')
        if depth not in ('off','light','standard','deep'):raise ValueError('无效的抗压搜索档位')
        STORE.mkdir(exist_ok=True);files._local(STORE)
        out=STORE/datetime.now().strftime('review-%Y%m%d-%H%M%S-%f')
        limit,n=('12','1') if body.get('quick') is True else ('180','3')
        cmd=['scan.py','--game',game,'--replay',self.replay,'--out',out,'--bot',bot,
              '--side',str(side),'--limit',limit,'--trials',n,'--defense',depth,'--scope',scope,'--run','--install']
        if body.get('video') is True:cmd+=['--video']
        self.run('扫描与导出' if '--video' in cmd else '分析对局',cmd,out)

def serve():
    ui=Studio();secret=secrets.token_urlsafe(30)
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def send_data(self,data,typ='application/json',code=200):
            self.send_response(code);self.send_header('Content-Type',typ+'; charset=utf-8')
            self.send_header('Cache-Control','no-store');self.send_header('X-Frame-Options','DENY')
            self.send_header('Referrer-Policy','no-referrer')
            self.send_header('Content-Security-Policy',"default-src 'none'; img-src data:; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
            self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
        def do_GET(self):
            if self.headers.get('Host')!=host or self.path!='/':return self.send_data(b'{}',code=404)
            self.send_data(page,'text/html')
        def do_POST(self):
            if self.path!='/action' or self.headers.get('Host')!=host or self.headers.get('Origin')!='http://'+host or self.headers.get('X-Session')!=secret:
                return self.send_data(b'{}',code=403)
            with ui.lock:
                ui.touch=time.monotonic();stop=False
                try:
                    n=int(self.headers.get('Content-Length','0'));files._require(0<n<=80000,'请求异常')
                    request=json.loads(self.rfile.read(n))
                    payload=ui.ask(request);response=ui.snapshot()
                    if request.get('action')=='catalog':response['catalog']=payload
                    if request.get('action')=='combo_page':response['combo']=payload
                    stop=request.get('action')=='quit'
                except Exception as e:response={**ui.snapshot(),'error':str(e)[:600]}
                self.send_data(json.dumps(response,ensure_ascii=False).encode())
                if stop:
                    # Send and close the HTTP response before releasing the
                    # portable launcher's main thread on Windows.
                    self.wfile.flush()
                    self.close_connection=True
                    self.server.shutdown()
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    host='127.0.0.1:'+str(server.server_port)
    page=studio_html().encode()
    url='http://'+host+'/#'+secret
    def reap():
        while True:
            time.sleep(20)
            if not ui.job['running'] and time.monotonic()-ui.touch>300:
                server.shutdown();return
    threading.Thread(target=reap,daemon=True).start()
    print('本机复盘工作台已启动，请保持窗口打开。\n'+url,flush=True)
    try:
        opened = os.startfile(url) if NATIVE else webbrowser.open(url)
    except OSError:
        opened = False
    if opened is False:
        print('无法自动打开浏览器，请将上方完整地址复制到本机浏览器。请勿分享该地址。', flush=True)
    try:server.serve_forever()
    finally:server.server_close()

if __name__=='__main__':
    if (len(sys.argv)==4 and sys.argv[1] in ('--export','--recover')) or (len(sys.argv)==5 and sys.argv[1]=='--record'):
        try:export_again(Path(sys.argv[2]),Path(sys.argv[3]),recover_only=sys.argv[1]=='--recover',
                         ids=sys.argv[4].split(',') if sys.argv[1]=='--record' else None)
        except (ValueError,OSError,subprocess.SubprocessError) as exc:sys.exit(f'视频导出未完成。{exc}')
    else:serve()
