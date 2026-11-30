import pathlib
import sys
import threading
import unittest
import urllib.request

sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]))
import adm_video as video
import adm_device_lab as lab


class ContinuousVideoTests(unittest.TestCase):
    def test_jpeg_boundaries(self):
        a=b"\xff\xd8abc\xff\xd9"
        b=b"\xff\xd8def\xff\xd9"
        self.assertEqual(list(video.jpeg_frames([b"garbage\xff",a[1:4],a[4:]+b[:1],b[1:]])),[a,b])
        with self.assertRaises(ValueError):
            list(video.jpeg_frames([b"\xff\xd8"+b"x"*(video.MAX_JPEG+1)]))

    def test_pair_and_duration(self):
        a={"role":"client","action":"continuous_video","seconds":60}
        b={"role":"tasker","action":"continuous_video","seconds":60}
        self.assertEqual(lab.validate_steps([a,b]),[a,b])
        for invalid in ([a,a],[a,dict(b,seconds=61)],[dict(a,seconds=121)],[a,{"role":"tasker","action":"screenshot"}]):
            with self.assertRaises(ValueError):
                lab.validate_steps(invalid)

    def test_loopback_capability_required(self):
        from urllib.error import HTTPError
        event=threading.Event()
        server=video.VideoHTTPServer({"client":None},"test-token",event)
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            self.assertEqual(server.server_address[0],"127.0.0.1")
            with self.assertRaises(HTTPError) as cm:
                urllib.request.urlopen("http://127.0.0.1:%s/video/bad/client"%server.server_port,timeout=2)
            self.assertEqual(cm.exception.code,404)
        finally:
            event.set()
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


    def test_continuous_response_and_revocation(self):
        import time
        class Channel:
            def __init__(self):
                self.stop_event=threading.Event()
            def snapshot(self):
                return {"state":"streaming"}
            def get_frame(self,after,timeout=1):
                time.sleep(0.02)
                return after+1,b"\xff\xd8fixture\xff\xd9"
        event=threading.Event()
        server=video.VideoHTTPServer({"client":Channel(),"tasker":Channel()},"test-token",event)
        server.authorized_until=time.monotonic()+4
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            url="http://127.0.0.1:%s/video/test-token/"%server.server_port
            with urllib.request.urlopen(url+"client",timeout=2) as first, urllib.request.urlopen(url+"tasker",timeout=2) as second:
                self.assertIn("multipart/x-mixed-replace",first.headers["Content-Type"])
                self.assertIn(b"\xff\xd8fixture\xff\xd9",first.read(150))
                self.assertIn(b"\xff\xd8fixture\xff\xd9",second.read(150))
                server.authorized_until=0
                self.assertLess(len(first.read(100000)),100000)
                self.assertLess(len(second.read(100000)),100000)
        finally:
            event.set()
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


    def test_actual_ffmpeg_pipeline(self):
        import subprocess
        ffmpeg=video.ffmpeg_path()
        if not ffmpeg:
            self.skipTest("Install FFmpeg to exercise continuous encoded capture")
        encoders=subprocess.check_output([ffmpeg,"-hide_banner","-encoders"],stderr=subprocess.DEVNULL,timeout=10).decode()
        if "libx264" not in encoders:
            self.skipTest("Fixture requires libx264 encoder")
        h264=subprocess.check_output([ffmpeg,"-hide_banner","-loglevel","error","-f","lavfi","-i",
            "testsrc2=size=320x240:rate=30","-t","2","-c:v","libx264","-preset","ultrafast",
            "-tune","zerolatency","-f","h264","pipe:1"],timeout=15)
        data=subprocess.check_output([ffmpeg,"-hide_banner","-loglevel","error","-probesize","32768",
            "-analyzeduration","0","-f","h264","-i","pipe:0","-an","-vf",
            "fps=12,scale=960:960:force_original_aspect_ratio=decrease:force_divisible_by=2",
            "-c:v","mjpeg","-q:v","5","-f","image2pipe","pipe:1"],input=h264,timeout=15)
        frames=list(video.jpeg_frames(data[i:i+65536] for i in range(0,len(data),65536)))
        self.assertGreaterEqual(len(frames),20)
        self.assertTrue(all(f.startswith(b"\xff\xd8") and f.endswith(b"\xff\xd9") for f in frames))
