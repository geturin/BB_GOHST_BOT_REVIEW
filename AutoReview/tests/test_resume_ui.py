"""Exercise Studio history with an interrupted v1.1 export. No actual game process."""
import json
import shutil
import unittest
from unittest.mock import patch

import studio
import test_render as tr


class ResumeHistory(unittest.TestCase):
    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'needs FFmpeg')
    def test_failed_to_partial_to_complete(self):
        env = tr.Render()
        env.setUp()
        self.addCleanup(env.doCleanups)
        env.out = env.out.rename(env.root/'review-20250102-170000-000000')
        env.report_path = env.out/'report.json'
        env.report.update(settings=dict(video_scope='smart'),matchup='Ragna vs Jin', bot='Player A vs Jin [Review]', rounds=[3876,2241])
        coords = [(1,1742), (2,606), (1,1569), (1,100)]
        for point, (r, f) in zip(env.report['points'],coords):
            point.update(id=f'R{r}-F{f}', round=r, frame=f)
            point['runs'][0]['first']=0
        env.report['points'][-1]['score']=1
        snapshot=json.dumps(env.report).encode()
        env.report_path.write_bytes(snapshot)
        (env.out/'report.html').write_bytes(b'v1.1')
        (env.out/'export-error.txt').write_bytes(b'Replay changed. Capture cancelled.')
        (env.cache/env.cache_name).rename(env.out/env.cache_name)
        env.previous_job(['R1-F1569','R1-F1742'])
        with patch.object(studio,'STORE',env.root), patch('install_im.game_exe', side_effect=AssertionError('no game')):
            def status():
                h, = studio.histories()
                self.assertEqual(h['expected'],3)
                return h['resume'], h['incomplete'], h['video'], studio.best_report(env.out).name
            self.assertEqual(status(),(True,True,0,'report.html'))
            studio.export_again(env.game,env.out,recover_only=True)
            self.assertEqual(status(),(True,True,2,'partial-2.html'))
            env.capture('R2-F606')
            studio.export_again(env.game,env.out,recover_only=True)
            self.assertEqual(status(),(False,False,3,'with-video.html'))
            self.assertEqual(env.report_path.read_bytes(),snapshot)
            self.assertEqual((env.out/'report.html').read_bytes(),b'v1.1')
            self.assertIn('R2-F606',(env.out/'with-video.html').read_text('utf8'))
