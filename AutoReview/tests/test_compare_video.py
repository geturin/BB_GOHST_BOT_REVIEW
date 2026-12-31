"""Pure synthetic RGB fixtures, temporary files only. Run from AutoReview/."""
import copy
import contextlib
import io
import json
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest

import compare_video as cv


RED=(230,20,30)
BLUE=(10,40,210)
GREEN=(10,205,30)
YELLOW=(225,210,40)


def bmp(path,rgb,w=64,h=36):
    # Same top-down BGRA layout as upstream TestUi::SaveBmp.
    size=4*w*h
    header=struct.pack('<2sI4xIIiiHHII16x',b'BM',54+size,54,40,w,-h,1,32,0,size)
    path.write_bytes(header+bytes((*reversed(rgb),0))*w*h)


def run(args):
    return subprocess.check_output(['ffmpeg','-v','error','-nostdin',*map(str,args)])


def video(path,hz,n,colors):
    run(['-f','lavfi','-i',f'color=c=0x{bytes(colors[0]).hex()}:s=64x36:r={hz}:d=1',
         '-f','lavfi','-i','anullsrc=d=1','-vf',
         "drawbox=w=iw:h=ih:t=fill:color=0x"+bytes(colors[1]).hex()+":enable='gte(n,"+str(n)+")'",
         '-c:v','libx264','-threads','1','-c:a','aac',path])


def pixels(path):
    # The frame centers are solid; scale to two half-image samples.
    data=run(['-i',path,'-vf','crop=960:20:0:170,scale=16:2:flags=neighbor',
              '-pix_fmt','rgb24','-f','rawvideo','-'])
    return [tuple(data[i+12:i+15]+data[i+36:i+39]) for i in range(0,len(data),96)]


def cli(*argv):
    with contextlib.redirect_stdout(io.StringIO()) as s:
        cv.main(list(map(str,argv)))
    return json.loads(s.getvalue())


class Capture(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(prefix='bb temp ')
        self.addCleanup(temp.cleanup)
        self.base=Path(temp.name)
        self.root=self.base/'captures'
        self.out=self.base/'video'
        self.key='R2-F624'
        self.folder=self.root/self.key
        self.file=self.folder/'pair.txt'
        self.metadata='BBPAIR 1 0123456789abcdef\r\n2 624 2 4\r\n15550544\r\n'
        for side,before,after in [('original',RED,GREEN),('ghost',BLUE,YELLOW)]:
            src=self.folder/side
            src.mkdir(parents=True)
            for i in range(4):
                bmp(src/f'{i:04d}.bmp',before if i<2 else after)
        self.file.write_bytes(self.metadata.encode('ascii'))
        run1=dict(seed=42,length=4,inputs=[[5,i,3] for i in (21,85,5,68)],
                  original=dict(dealt=0,taken=1000),ghost=dict(dealt=999,taken=-20))
        run0=dict(run1,inputs=[[5,5,3]]*4)  # same seed, different Ghost sequence
        self.point=dict(id=self.key,round=2,frame=624,representative=1,runs=[run0,run1])
        self.report=dict(replay_id='0123456789abcdef',demo=False,side=2,
                         points=[self.point,dict(self.point,id='R1-F612',round=1,frame=612)])
        self.report_file=self.base/'report.json'
        self.report_file.write_text(json.dumps(self.report),encoding='utf-8')

    def test_identity_sequence_and_length(self):
        self.assertEqual(len(cv.capture_jobs(self.report,self.root)),1)
        for source,bad in [('BBPAIR 1','BBPAIR 2'),('0123456789abcdef','1123456789abcdef'),
                           ('624 2','624 1'),('624 2','623 2'),('2 624','1 624'),
                           (' 2 4',' 2 3'),('15550544','155505'),('15550544','05050505')]:
            with self.subTest(bad=bad):
                self.file.write_text(self.metadata.replace(source,bad),encoding='ascii',newline='')
                with self.assertRaises(ValueError):
                    cv.capture_jobs(self.report,self.root)
        self.file.unlink()
        with self.assertRaises(ValueError):
            cv.capture_jobs(self.report,self.root)

    def test_bad_report(self):
        for key,val in [('demo',True),('side',True),('side',1),('replay_id','0123456789ABCDEF')]:
            with self.assertRaises(ValueError):
                cv.capture_jobs(dict(self.report,**{key:val}),self.root)
        for key,val in [('representative',0),('representative',-1),('frame',625)]:
            with self.assertRaises(ValueError):
                cv.capture_jobs(dict(self.report,points=[dict(self.point,**{key:val})]),self.root)
        report=copy.deepcopy(self.report)
        report['points'][0]['runs'][1]['inputs'].pop()
        with self.assertRaises(ValueError):
            cv.capture_jobs(report,self.root)

    def test_missing_early_ko_extra_and_unknown(self):
        for name in ['0001.bmp','0003.bmp']:
            p=self.folder/'ghost'/name
            p.unlink()
            with self.assertRaises(ValueError):
                cv.capture_jobs(self.report,self.root)
            bmp(p,RED)
        p=self.folder/'original'/'0004.bmp'
        bmp(p,RED)
        with self.assertRaises(ValueError):
            cv.capture_jobs(self.report,self.root)
        p.unlink()
        (self.root/'unknown').mkdir()
        with self.assertRaises(ValueError):
            cv.capture_jobs(self.report,self.root)
        self.assertEqual(len(cv.capture_jobs(self.report,self.root,self.key)),1)
        with self.assertRaises(ValueError):
            cv.capture_jobs(self.report,self.root,'R1-F612')

    def test_bmp_payload(self):
        src=cv.Source.open(self.folder/'original')
        src.check(0,3)
        p=src.path/'0002.bmp'
        bmp(p,RED,w=128)
        with self.assertRaisesRegex(ValueError,'dimensions changed'):
            src.check(0,3)
        p.write_bytes(p.read_bytes()[:-1])
        with self.assertRaisesRegex(ValueError,'truncated'):
            src.check(0,3)

    def independent(self,orig,ghost):
        run=self.point['runs'][1]
        run.update(original_length=orig,length=ghost,first=0,inputs=[[5,21,3] for _ in range(ghost)])
        for label,n,before,after in [('original',orig,RED,GREEN),('ghost',ghost,BLUE,YELLOW)]:
            folder=self.folder/label
            for f in folder.glob('*.bmp'):
                f.unlink()
            for i in range(n):
                bmp(folder/f'{i:04d}.bmp',before if i+1<n else after)
        self.report_file.write_text(json.dumps(self.report),encoding='utf-8')
        self.file.write_text(f'BBPAIR 2 0123456789abcdef\n2 624 2 {ghost} {orig}\n'+('15'*ghost)+'\n',encoding='ascii')

    def test_independent_frame_and_receipt_checks(self):
        self.independent(2,6)
        job,=cv.capture_jobs(self.report,self.root)
        self.assertEqual(job['frame_counts'],{'original':2,'ghost':6})
        meta=self.file.read_text()
        for bad in [meta.replace('BBPAIR 2','BBPAIR 1'),meta.replace('2 6 2','2 2 6'),
                    meta.replace('2 6 2','2 6'),meta.replace('1515','1516')]:
            self.file.write_text(bad)
            with self.assertRaises(ValueError):
                cv.capture_jobs(self.report,self.root)
        self.file.write_text(meta)
        # Exactly the recorded length on each side, never use padding to hide missing files.
        (self.folder/'ghost'/'0005.bmp').unlink()
        with self.assertRaisesRegex(ValueError,'6 ghost'):
            cv.capture_jobs(self.report,self.root)
        self.independent(5,2)
        bmp(self.folder/'original'/'0005.bmp',GREEN)
        with self.assertRaisesRegex(ValueError,'5 original'):
            cv.capture_jobs(self.report,self.root)
        self.independent(3,3)
        self.assertEqual(cv.capture_jobs(self.report,self.root)[0]['frame_counts']['ghost'],3)
        self.file.write_text('BBPAIR 1 0123456789abcdef\n2 624 2 3\n151515\n')
        with self.assertRaises(ValueError):
            cv.capture_jobs(self.report,self.root)

    def test_independent_limits(self):
        self.assertEqual(cv.capture_lengths({'length':120}),(120,120))
        self.assertEqual(cv.capture_lengths({'length':900,'original_length':1}),(1,900))
        self.assertEqual(cv.capture_lengths({'length':1,'original_length':900}),(900,1))
        for run in [dict(length=241),dict(length=901,original_length=90),
                    dict(length=20,original_length=901),dict(length=5,original_length=0),
                    dict(length=3,original_length=True),dict(length=3,original_length=None)]:
            with self.assertRaises(ValueError):
                cv.capture_lengths(run)

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'needs FFmpeg')
    def test_probe_caption_video(self):
        self.point.update(defense=True)
        self.point['runs'][1].update(command='5→1→623C',offset=-3,seed=0)
        self.independent(4,4)
        row,=cli('capture',self.report_file,self.root,self.out,'--panel-width',480)
        self.assertEqual(row['frames'],4)
        self.assert_colors(self.out/(self.key+'.mp4'),4,3)
        self.point['runs'][1].update(command='INVALID')
        self.independent(4,4)
        with self.assertRaisesRegex(ValueError,'invalid probe command'):
            cli('capture',self.report_file,self.root,self.base/'stop','--panel-width',480)

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'needs FFmpeg')
    def test_original_or_ghost_can_end_first(self):
        for a,b in [(2,6),(7,3),(1,5),(6,1),(4,4)]:
            with self.subTest(original=a,ghost=b):
                self.independent(a,b)
                output=self.out/f'{a}-{b}'
                row,=cli('capture',self.report_file,self.root,output,'--panel-width',480)
                path=output/(self.key+'.mp4')
                self.assertEqual(row['frames'],max(a,b))
                self.assertEqual(row['original']['frames'],a)
                self.assertEqual(row['ghost']['frames'],b)
                self.assertEqual(row['original']['held_frames'],max(a,b)-a)
                self.assertEqual(row['ghost']['held_frames'],max(a,b)-b)
                frames=pixels(path)
                self.assertEqual(len(frames),max(a,b))
                for i,actual in enumerate(frames):
                    expected=(RED if i<a-1 else GREEN)+(BLUE if i<b-1 else YELLOW)
                    self.assertLess(max(abs(x-y) for x,y in zip(actual,expected)),20,(i,actual))
                # The HOLD badge is red only after the final real frame.
                if a!=b:
                    x=118+(0 if a<b else 480)
                    crop=run(['-i',path,'-vf',f'crop=4:4:{x}:16,scale=1:1,format=rgb24',
                              '-f','rawvideo','-'])
                    self.assertEqual(len(crop),3*max(a,b))
                    for i in range(max(a,b)):
                        red,green,blue=crop[3*i:3*i+3]
                        self.assertEqual(red>green+60 and red>blue+40,i>=min(a,b),(i,red,green,blue))

    def assert_colors(self,path,n,change):
        frames=pixels(path)
        self.assertEqual(len(frames),n)
        for i,actual in enumerate(frames):
            expected=RED+BLUE if i<change else GREEN+YELLOW
            self.assertLess(max(abs(a-b) for a,b in zip(actual,expected)),20,(i,actual))

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'needs FFmpeg')
    def test_render_capture_no_overwrite(self):
        args=['capture',self.report_file,self.root,self.out,'--panel-width',480]
        rows=cli(*args)
        path=self.out/(self.key+'.mp4')
        self.assertEqual(rows[0]['fps'],'60')
        self.assertTrue(rows[0]['inputs_checked'])
        self.assertEqual(rows[0]['branch_frame'],0)
        self.assert_colors(path,4,2)
        first=path.read_bytes()
        with self.assertRaises(ValueError):
            cli(*args)
        self.assertEqual(first,path.read_bytes())

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'needs FFmpeg')
    def test_video_alignment_audio_and_short_source(self):
        a,b=self.base/'a.mp4',self.base/'b.mp4'
        video(a,60,18,(RED,GREEN))
        video(b,30,20,(BLUE,YELLOW))
        item={'id':'testSync','original':a.name,'ghost':b.name,'original_anchor':'0.3s',
              'ghost_anchor':20,'lead':'4f','duration':'0.2s','original_label':"A':%{n}"}
        plan=self.base/'batch.json'
        plan.write_text(json.dumps({'jobs':[item]}),encoding='utf-8')
        rows=cli('batch',plan,self.out,'--panel-width',480)
        self.assertEqual(rows[0]['fps'],'30')
        self.assertEqual(rows[0]['original']['first'],10)
        self.assertEqual(rows[0]['branch_frame'],4)
        self.assertFalse(rows[0]['inputs_checked'])
        path=self.out/'testSync.mp4'
        stream,=cv.probe(path,'-show_streams')['streams']
        self.assertEqual(stream['codec_type'],'video')
        self.assert_colors(path,10,4)
        out=self.base/'bad.mp4'
        args=['pair',a,b,out,'--original-anchor','18f','--ghost-anchor','20f']
        for seconds,lead in [('0.5s','0f'),('0.1s','0.4s')]:
            with self.assertRaisesRegex(ValueError,'before'):
                cli(*args,'--duration',seconds,'--lead',lead)
            self.assertFalse(out.exists())


if __name__=='__main__':
    unittest.main()
