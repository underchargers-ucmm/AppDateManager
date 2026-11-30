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
