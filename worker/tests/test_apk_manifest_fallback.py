"""Regression coverage for malformed apkanalyzer XML with compiled APK fallback."""
import pathlib
import struct
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import adm_android as android


def chunk(kind, header, body):
    return struct.pack("<HHI", kind, 8 + len(header), 8 + len(header) + len(body)) + header + body


def manifest(debuggable=0, *, utf8=True, broken=False):
    strings = ["manifest", "package", "com.example.release", "versionCode", "versionName",
               "1.2.3", "application", "debuggable", "http://schemas.android.com/apk/res/android",
               "meta-data", "name", "value", "expo.modules.updates.EXPO_UPDATE_URL", "https://example.test/a?x=1&y=2"]
    offsets, pool = [], b""
    for s in strings:
        offsets.append(len(pool))
        if utf8:
            b = s.encode()
            pool += bytes((len(s), len(b))) + b + b"\0"
        else:
            b = s.encode("utf-16-le")
            pool += struct.pack("<H", len(s)) + b + b"\0\0"
    pool += b"\0" * (-len(pool) % 4)
    encoded = chunk(1, struct.pack("<IIIII", len(strings), 0, 0x100 if utf8 else 0,
                                   28 + 4 * len(strings), 0),
                    struct.pack("<" + "I" * len(strings), *offsets) + pool)
    none = 0xffffffff
    node_header = struct.pack("<II", 1, none)
    def start(name, attrs):
        return chunk(0x102, node_header, struct.pack("<IIHHHHHH", none, name, 20, 20, len(attrs), 0, 0, 0)
                     + b"".join(struct.pack("<IIIHBBI", ns, key, none, 8, 0, typ, value)
                                for ns, key, typ, value in attrs))
    def end(name):
        return chunk(0x103, node_header, struct.pack("<II", none, name))
    encoded += start(0, [(none, 1, 3, 2), (8, 3, 0x10, 7), (8, 4, 3, 5)])
    encoded += start(6, [(8, 7, 0x12, debuggable)])
    encoded += start(9, [(8, 10, 3, 12), (8, 11, 3, 13)]) + end(9)
    encoded += end(6) + end(6 if broken else 0)
    return chunk(3, b"", encoded)


class Runner:
    env = {"PATH": ""}
    def __init__(self, output):
        self.output = output
    def text(self, cwd, args, label, **kwargs):
        if args[0] == "apksigner":
            return "Signer #1 certificate SHA-1 digest: " + "a" * 40 + "\nSigner #1 certificate SHA-256 digest: " + "b" * 64
        return self.output


class ManifestFallbackTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.apk = pathlib.Path(self.tmp.name) / "release.apk"
        self.config = {"package": "com.example.release", "sha1": "a" * 40, "sha256": "b" * 64}
    def write(self, data):
        with zipfile.ZipFile(self.apk, "w") as archive:
            archive.writestr("AndroidManifest.xml", data)
    def inspect(self, output='<manifest><application x="a&b"/></manifest>'):
        with patch.object(android, "tool", side_effect=lambda env, name: name):
            return android.inspect(Runner(output), self.apk.parent, self.apk, self.config)
    def test_fallback_recovers_typed_values_and_metadata(self):
        for utf8 in (True, False):
            with self.subTest(utf8=utf8):
                self.write(manifest(utf8=utf8))
                info, app = self.inspect()
                self.assertEqual(info["package"], self.config["package"])
                self.assertEqual(info["version_code"], 7)
                self.assertEqual(info["version_name"], "1.2.3")
                self.assertEqual(app.find("meta-data").get(android.ATTR + "value"), "https://example.test/a?x=1&y=2")
    def test_fallback_rejects_debuggable(self):
        self.write(manifest(debuggable=0xffffffff))
        with self.assertRaisesRegex(ValueError, "signed release"):
            self.inspect()
    def test_fallback_rejects_wrong_package_and_signer(self):
        self.write(manifest())
        self.config["package"] = "com.other"
        with self.assertRaisesRegex(ValueError, "package differs"):
            self.inspect()
        self.config["sha1"] = "c" * 40
        with self.assertRaisesRegex(ValueError, "certificate differs"):
            self.inspect()
    def test_fallback_rejects_corrupt_compiled_xml(self):
        self.write(manifest(broken=True))
        with self.assertRaisesRegex(ValueError, "compiled manifest validation failed"):
            self.inspect()
    def test_valid_text_path_unchanged(self):
        info, _ = self.inspect('<manifest xmlns:android="http://schemas.android.com/apk/res/android" package="com.example.release" android:versionCode="7" android:versionName="1.2.3"><application/></manifest>')
        self.assertEqual(info["version_code"], 7)
    def test_debuggable_reference_is_not_accepted(self):
        with self.assertRaisesRegex(ValueError, "signed release"):
            self.inspect('<manifest xmlns:android="http://schemas.android.com/apk/res/android" package="com.example.release" android:versionCode="7"><application android:debuggable="@bool/debug"/></manifest>')


if __name__ == "__main__":
    unittest.main()
