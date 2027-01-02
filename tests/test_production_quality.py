"""Local quality checks with synthetic inputs and no provider charges."""
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch
import json
import shutil
import subprocess
import tempfile
import wave

import numpy as np
from config.settings import Settings
from modules.media_engine import StockClient, MissingVisuals, screen_footage
from modules.narration_quality import clean_pcm, UnusableSpeech, RATE
from modules.youtube_studio_engine import AutonomousYouTubeStudio
from modules.video_providers import ProvidersWaiting


@skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),"FFmpeg required")
class ProductionQuality(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.studio = AutonomousYouTubeStudio(Settings(
            db_path=self.root/"studio.db", output_dir=self.root/"out",dry_run=True,footage_only=True,
            pixabay_api_key="test",pexels_api_key=""))

    def wav(self, values):
        dest = self.root/"speech.wav"
        with wave.open(str(dest),"wb") as wf:
            wf.setparams((1,2,RATE,0,"NONE","NONE"))
            wf.writeframes(np.asarray(values,dtype="<i2").tobytes())
        return dest

    def test_reject_silence_distortion_gap_and_bad_stream(self):
        signal = 9000*np.sin(2*np.pi*360*np.arange(RATE)/RATE)
        for values in (np.zeros(RATE), np.sign(signal)*32767, np.r_[signal,np.zeros(4*RATE),signal]):
            with self.assertRaises(UnusableSpeech):
                clean_pcm(self.wav(values))
        with self.assertRaises(UnusableSpeech):
            clean_pcm(self.root/"absent.wav")

    def test_matching_preserves_word_times_and_headroom(self):
        for amplitude in (1800,16000):
            samples = amplitude*np.sin(2*np.pi*270*np.arange(RATE)/RATE)
            processed = np.frombuffer(clean_pcm(self.wav(samples)),dtype="<i2").astype(float)/32768
            self.assertEqual(len(processed),RATE)
            self.assertLess(abs(processed).max(),.85)
            self.assertAlmostEqual(float(np.sqrt(np.mean(processed**2))),.1,delta=.005)

    def test_bad_narration_retries_only_failed_scene(self):
        scenes = [{"narration_text":"Hello"},{"narration_text":"World"}]
        calls = []
        def generate(text,voice,folder,network):
            calls.append(text)
            clip = folder/"clip.wav"
            value = 0 if len(calls)==2 else 5000
            shutil.copy(self.wav(value*np.sin(np.arange(RATE)/20)),clip)
            return clip,1,voice
        with patch.object(self.studio,"_generate_voiceover",side_effect=generate):
            with self.assertRaises(ProvidersWaiting):
                self.studio._timed_voiceover(scenes,"en-US-AndrewNeural",self.root,True)
            self.assertFalse((self.root/"scene_01/voice.json").exists())
            _,seconds,_ = self.studio._timed_voiceover(scenes,"en-US-AndrewNeural",self.root,True)
        self.assertEqual(calls,["Hello","World","World"])
        self.assertEqual(seconds,2)

    def test_real_footage_approval_relevance_and_reuse(self):
        scenes = [dict(scene_id=str(i),footage_keywords="river",duration_sec=4) for i in range(2)]
        def hit(i,tags):
            return dict(id=i,tags=tags,duration=6,pageURL=f"https://pixabay.com/videos/river-{i}/",
                        videos={"large":dict(url=str(i),width=1920,height=1080)})
        hits = [hit(1,"river animation"),hit(2,"road"),hit(3,"river"),hit(4,"river"),hit(5,"river")]
        self.studio.plan=SimpleNamespace(publish=True,approved_urls=" ".join(h["pageURL"] for h in hits if h["id"]!=3))
        downloads=[]
        def download(url,path):
            downloads.append(url)
            path.write_bytes(url.encode())
        def frames(path,orientation):
            return [("12" if path.read_bytes()==b"4" else "88")*144]*3
        response = Mock(status_code=200,headers={})
        with patch("modules.media_engine.requests.get",return_value=response), \
             patch.object(StockClient,"_download",side_effect=download), \
             patch("modules.media_engine.screen_footage",side_effect=frames):
            response.json.return_value={"hits":hits[:-1]}
            with self.assertRaises(MissingVisuals):
                self.studio._real_footage(scenes,self.root)
            # Simulate the next provider catalog after the required 24-hour cache period.
            from modules.pixabay import Pixabay
            with Pixabay("test",self.studio.db_path).db() as db:
                db.execute("UPDATE searches SET expires=0")
            response.json.return_value={"hits":hits}
            items,files = self.studio._real_footage(scenes,self.root)
            self.assertEqual(downloads,["4","5"])
            self.assertEqual(len(files),2)
            self.assertTrue(all(i["provider"]=="pixabay_video" for i in items))
            files[1].write_bytes(b"corrupt")
            self.studio._real_footage(scenes,self.root)
            self.assertEqual(downloads,["4","5","5"])

    def test_reject_static_low_resolution_and_corrupt_video(self):
        path = self.root/"stock.mp4"
        for source in ("color=black:size=1280x720","testsrc2=size=320x180","testsrc2=size=1280x720"):
            subprocess.run(["ffmpeg","-y","-v","error","-f","lavfi","-i",source,"-t","3",
                            "-preset","ultrafast","-c:v","libx264",str(path)],check=True)
            self.assertEqual(bool(screen_footage(path,"landscape")),source=="testsrc2=size=1280x720")
        path.write_bytes(b"bad video")
        self.assertFalse(screen_footage(path,"landscape"))
