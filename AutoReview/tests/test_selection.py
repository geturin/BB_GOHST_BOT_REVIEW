"""Scope, prior-report audit, and end-to-end Studio archive checks."""
import json
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import selection, studio, render, viewer
import test_batchvideo as batch


def point(n,score=80,command=None,r=2,first=10,**extra):
    result=dict(id=f'R{r}-F{n}',frame=n,round=r,score=score,representative=0,
                runs=[dict(command=command,first=first,length=120)],**extra)
    if command:result.update(defense=True)
    return result


class Decisions(unittest.TestCase):
    def test_repeated_uppercut_and_scopes(self):
        points=[point(1482,97.4,'623C'),point(1488,97.4,'623C'),point(1569,91,r=1,phase='立回',kind='解压反击'),
                point(1430,82.7,'623C'),point(1489,46,'2A'),point(1490,31,'623C',r=1),point(531,30.2,r=1,combo=True,route=True)]
        report=dict(points=points[::-1],settings={'adaptive':True})
        ix=selection.catalog(report)
        self.assertEqual(ix['items']['R2-F1488']['duplicate'],'R2-F1482')
        self.assertEqual(ix['items']['R1-F1569']['group'],'立回')
        self.assertEqual([p for p in ix['items'] if ix['items'][p]['duplicate']],['R2-F1488'])
        self.assertEqual(selection.target_ids(ix),[p['id'] for p in points if p['frame']!=1488])
        self.assertEqual(len(selection.target_ids(ix,'all')),7)
        self.assertEqual(selection.target_ids(ix,'smart'),['R1-F531','R1-F1569','R2-F1482'])
        self.assertEqual(selection.scope_for(report),'unique')
        self.assertEqual(selection.scope_for({}),'unique')
        self.assertRaises(ValueError,selection.target_ids,ix,'top100')
        self.assertEqual(len(report['points']),7)

    def test_unrelated_outcome_not_a_phase(self):
        report=dict(points=[point(1,kind='解压反击'),point(95,kind='扩大回报',phase='压制')])
        ix=selection.catalog(report)
        self.assertEqual(ix['items']['R2-F1']['phase'],'未记录')
        self.assertEqual(ix['items']['R2-F95']['group'],'压制')

    def test_local_history_diagnostics(self):
        with TemporaryDirectory() as tmp:
            out=Path(tmp)/'review-20250102-210000-000000'
            old=Path(tmp)/'review-20250102-170000-000000'
            different=Path(tmp)/'review-20250102-200000-000000'
            for path in (old,out,different):path.mkdir()
            meta=dict(replay_id='0123abcd0123abcd',model_sha256='a'*64,side=1,demo=False)
            prev=dict(**meta,points=[point(t,r=1) for t in (1569,1742,310,500,670,1100)])
            (old/'report.json').write_text(json.dumps(prev))
            (different/'report.json').write_text(json.dumps(dict(prev,model_sha256='b'*64,points=[point(1)])))
            report=dict(**meta,points=[point(1569,91,r=1),point(561,91,r=1)])
            ix=selection.catalog(report)
            audit=[dict(round=1,frame=t,runs=[dict(score=17)]*2,priority=score)
                   for t,score in [(310,16),(500,53),(670,28)]]
            audit[2]['runs'][0]['score']=8
            audit.append(dict(round=1,frame=1100,failed={'0':'test error'}))
            self.assertIn('缺少',selection.changes(out,report,ix)[1]['note'])
            (out/'audit.json').write_text(json.dumps(audit))
            notes=selection.changes(out,report,ix)
            notes={r['id']:r['note'] for r in notes}
            for frame,explain in [(1569,'仍保留'),(1742,'未采样'),(310,'低于门槛'),(500,'R1-F561'),(670,'未过半'),(1100,'test error')]:
                self.assertIn(explain,notes['R1-F'+str(frame)])
            self.assertEqual(selection.changes(out,dict(report,side=2),ix),[])


class History(unittest.TestCase):
    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'needs FFmpeg')
    def test_previous_three_to_all_35_real_encoding(self):
        # The actual CLI, MP4 encoder, per-file stamps, and viewer are exercised.
        # Only the game process and its small synthetic image pairs are simulated.
        spawn=subprocess.Popen
        encode=render.compare_video.main
        env=batch.BatchVideo()
        env.setUp()
        self.addCleanup(env.doCleanups)
        env.out=env.out.rename(env.root/'review-20250102-210000-000000')
        env.report_path=env.out/'report.json'
        (env.cache/env.cache_name).rename(env.out/env.cache_name)
        env.report.update(matchup='Ragna / Jin',bot='Player A vs Jin [Review]',rounds=[3876,2241],tested=180,rejected=0)
        for item in env.report['points']:
            item.update(kind='扩大回报',reason='test',attempts=1,improved=1,median=1)
            item['runs'][0].update(first=0,score=20,swing=130,turn=False)
        env.snapshot=json.dumps(env.report).encode('utf8')
        env.report_path.write_bytes(env.snapshot)
        (env.out/'report.html').write_bytes(b'v1.3')
        (env.out/'with-video.html').write_bytes(b'previous')
        def process(*args,**kwargs):
            if args[0][0]==str(env.exe):return env.simulate(*args,**kwargs)
            return spawn(*args,**kwargs)
        env.launch.side_effect=process
        env.encoder.side_effect=encode
        with patch.object(studio,'STORE',env.root):
            previous=[env.all_ids[i] for i in (0,1,31)]
            env.execute(previous)
            self.assertEqual(len(env.jobs),1)
            row,=studio.histories()
            self.assertEqual((row['video'],row['count'],row['expected'],row['incomplete']),(3,35,35,True))
            catalog=studio.video_catalog(env.out)
            self.assertEqual([p['rank'] for p in catalog['items'] if p['video']],[1,2,32])
            old={path:path.read_bytes() for path in (env.out/'videos').glob('*.mp4')}
            studio.export_again(env.game,env.out)
            row,=studio.histories()
            self.assertEqual((row['video'],row['done'],row['incomplete']),(35,35,False))
            missing=[k for k in env.order if k not in previous]
            self.assertEqual(len(missing),32)
            self.assertEqual(len(env.jobs),2)  # import of three classic clips, then one game for all 32
            self.assertEqual(env.jobs[1],missing)
            self.assertEqual(env.published,missing)
            self.assertEqual(env.acknowledged,missing)
            self.assertEqual(len(list(env.captures.rglob('pair.txt'))),32)
            self.assertFalse(list(env.captures.rglob('*.bmp')))
            self.assertEqual(env.encoder.call_count,35)
            self.assertEqual(len(render.completed(env.out,env.report)),35)
            self.assertTrue(all(p.read_bytes()==content for p,content in old.items()))
            self.assertEqual((env.out/'with-video.html').read_bytes(),b'previous')
            self.assertEqual(env.report_path.read_bytes(),env.snapshot)
            page=studio.playback_page(env.out,*studio.report_status(env.out))
            self.assertIn('R2-F1488',page.read_text('utf8'))
            studio.export_again(env.game,env.out,ids=[env.all_ids[-1]])
            self.assertEqual(len(env.jobs),2)
            # Updating a legacy clip must preserve the old video and give the
            # new view a distinct path even when the number of clips is equal.
            target=env.all_ids[0]
            studio.export_again(env.game,env.out,ids=[target])
            self.assertEqual(len(env.jobs),3)
            self.assertEqual(env.jobs[2],[target])
            self.assertEqual(env.acknowledged,missing+[target])
            self.assertEqual(env.encoder.call_count,36)
            self.assertFalse(list(env.captures.rglob('*.bmp')))
            self.assertTrue(all(p.read_bytes()==content for p,content in old.items()))
            selected=studio.report_status(env.out)
            self.assertTrue(render.is_context(selected[-1][target]))
            self.assertEqual(len(selected[-1]),35)
            new_page=studio.playback_page(env.out,*selected)
            self.assertNotEqual(new_page,page)
            self.assertIn('context_videos',new_page.read_text('utf8'))
