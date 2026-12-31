"""Synthetic BBPAIR 3 receipts, colored BMPs and actual FFmpeg output."""
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import compare_video as cv
import selection


def bmp(path,rgb):
    n=4*64*36
    path.write_bytes(struct.pack('<2sI4xIIiiHHII16x',b'BM',54+n,54,40,64,-36,1,32,0,n)
                     +bytes((*reversed(rgb),0))*64*36)


def pixels(path):
    return subprocess.check_output(['ffmpeg','-v','error','-nostdin','-i',str(path),
             '-vf','crop=960:20:0:170,scale=16:2:flags=neighbor','-pix_fmt','rgb24','-f','rawvideo','-'])


PRE=(55,55,55)
POST=(230,200,30)
A=(180,30,30)
B=(20,40,205)
SAME=(170,170,170)
FFMPEG=shutil.which('ffmpeg') and shutil.which('ffprobe')


class Context(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base=Path(temp.name)
        self.root=self.base/'capture'
        self.key='R1-F625'
        self.folder=self.root/self.key
        self.receipt=self.folder/'pair.txt'

    def create(self,first=2,a=5,b=7,lead=3,post_a=2,post_b=3,old=False):
        keys=[[5,21 if j==first else 5,4] for j in range(b)]
        self.run_data=dict(seed=42,length=b,inputs=keys,first=first,
                original=dict(dealt=90,taken=100),ghost=dict(dealt=600,taken=0))
        if not old:self.run_data['original_length']=a
        self.point=dict(id=self.key,round=1,frame=625,representative=0,runs=[self.run_data])
        self.report=dict(replay_id='0123456789abcdef',rounds=[4000],demo=False,side=2,points=[self.point])
        self.colors={}
        for name,n,tail,col in [('original',a,post_a,A),('ghost',b,post_b,B)]:
            folder=self.folder/name
            folder.mkdir(parents=True)
            frames=[PRE]*lead+[col if first is not None and i>=first else SAME for i in range(n)]+[POST]*tail
            self.colors[name]=frames
            for i,rgb in enumerate(frames):bmp(folder/f'{i:04d}.bmp',rgb)
        self.receipt.write_text('BBPAIR 3 0123456789abcdef\n'
                f'1 625 2 {b} {a} {lead} {post_a} {post_b}\n'
                +bytes(row[1] for row in keys).hex()+'\n',encoding='ascii')
        self.plan=(lead,max(2,post_a),max(3,post_b))

    def job(self):
        with patch.object(selection,'context_lengths',return_value=self.plan):
            job,=cv.capture_jobs(self.report,self.root)
        return job

    def test_full_bounds_and_identity(self):
        self.create()
        job=self.job()
        self.assertEqual(job['frame_counts'],dict(original=10,ghost=13))
        self.assertEqual(job['context'],(3,2,3))
        raw=self.receipt.read_text()
        for a,b in [(' 3 2 3',' 2 2 3'),(' 3 2 3',' 4 2 3'),(' 3 2 3',' 3 -1 3'),
                    (' 3 2 3',' 3 3 3'),(' 3 2 3',' 3 2 4'),(' 3 2 3',' 3 2 03'),
                    (' 3 2 3',' 3 2'),(' 3 2 3',' 3  2 3'),(' 3 2 3',' 3 2 3 0'),
                    (' 625 ',' 624 '),('2 7 5','1 7 5'),('2 7 5','2 5 7'),('050515','050505'),
                    ('0123456789abcdef','0123456789abcdef0'),('BBPAIR 3','BBPAIR 2')]:
            with self.subTest(b=b):
                self.receipt.write_text(raw.replace(a,b))
                with self.assertRaises(ValueError):self.job()
        self.receipt.write_text(raw)
        self.run_data['first']=3
        with self.assertRaisesRegex(ValueError,'first differing'):self.job()
        self.run_data['first']=2
        (self.folder/'ghost'/'0012.bmp').unlink()
        with self.assertRaisesRegex(ValueError,'13 ghost'):self.job()

    def test_old_report_and_ko_shortened_tails(self):
        self.create(a=7,b=7,post_a=0,post_b=1,old=True)
        job=self.job()
        self.assertEqual(job['frame_counts'],dict(original=10,ghost=11))
        self.assertEqual(cv.context_timing(self.run_data,job['context']),
                dict(trim=0,branch=5,frames=11,ends=[10,11],core_ends=[10,10]))

    def test_exact_planned_context(self):
        self.create(first=17,a=24,b=25,lead=43,post_a=0,post_b=0)
        self.assertEqual(selection.context_lengths(self.report,self.point)[0],43)
        job,=cv.capture_jobs(self.report,self.root)
        self.assertEqual(cv.context_timing(self.run_data,job['context'])['branch'],60)

    def encode(self):
        job=self.job()
        path=self.base/'test.mp4'
        labels=[]
        def capture_graph(tmp,*args,**kwargs):
            graph(tmp,*args,**kwargs)
            labels.extend(file.read_text() for file in tmp.glob('field*.txt'))
        graph=cv.graph
        with patch.object(cv,'graph',side_effect=capture_graph):
            row=cv.render(job,path,480)
        data=pixels(path)
        self.assertEqual(len(data),96*row['frames'])
        for i in range(row['frames']):
            j=i+row['timing']['trim']
            rgb=tuple(data[i*96+12:i*96+15]+data[i*96+36:i*96+39])
            left,right=(self.colors[k] for k in ('original','ghost'))
            expected=left[min(j,len(left)-1)]+right[min(j,len(right)-1)]
            self.assertLess(max(abs(a-b) for a,b in zip(rgb,expected)),20,(i,rgb,expected))
        return row,labels

    @unittest.skipUnless(FFMPEG,'needs FFmpeg')
    def test_both_real_tails_and_first_difference(self):
        self.create()
        row,labels=self.encode()
        self.assertEqual((row['branch_frame'],row['frames']),(5,13))
        self.assertEqual(row['original']['held_frames'],3)
        self.assertEqual(row['ghost']['held_frames'],0)
        self.assertIn('LEAD-IN',labels)
        self.assertIn('POST',labels)
        self.assertIn('HOLD',labels)
        self.assertIn('FIRST DIFF   F627',labels)
        self.assertIn('CORE    DEALT 600    TAKEN 0',labels)

    @unittest.skipUnless(FFMPEG,'needs FFmpeg')
    def test_crop_long_shared_prefix_and_preserve_first_change(self):
        self.create(first=68,a=72,b=70,lead=0,post_a=3,post_b=0)
        row,labels=self.encode()
        self.assertEqual((row['branch_frame'],row['frames']),(60,67))
        self.assertEqual(row['original']['first'],8)
        self.assertEqual(row['ghost']['held_frames'],5)
        self.assertIn('FIRST DIFF   F693',labels)

    @unittest.skipUnless(FFMPEG,'needs FFmpeg')
    def test_original_ended_even_before_trim(self):
        self.create(first=67,a=2,b=70,lead=0,post_a=0,post_b=2)
        row,labels=self.encode()
        self.assertEqual(row['branch_frame'],60)
        self.assertEqual(row['timing']['ends'],[0,65])
        self.assertEqual(row['original']['held_frames'],65)
        self.assertEqual(row['original']['first'],1)
        self.assertIn('HOLD',labels)
