# Bob build tool
# Copyright (C) 2017  Jan Klötzke
#
# SPDX-License-Identifier: GPL-3.0-or-later

from shlex import quote
from urllib.parse import quote as urlquote
from unittest import TestCase, skipIf
from unittest.mock import MagicMock, patch
import asyncio
import contextlib
import errno
import concurrent.futures
import os, stat
import subprocess
import shutil
import tempfile
import hashlib
import io
import sys
import tarfile
import schema

from mocks.http_server import HttpServerMock

from bob.scm import UrlScm
from bob.scm.url import parseMode, dumpMode
from bob.invoker import Invoker, InvocationError
from bob.errors import ParseError, BuildError
from bob.utils import asHexStr, runInEventLoop, getProcessPoolExecutor, isWindows

# Do not wait between retries.
noRetryDelay = patch.object(UrlScm, "RETRY_DELAY", 0)

# Starting and stopping a process pool is expensive. Share it between all tests.
processPool = None

def setUpModule():
    global processPool
    noRetryDelay.start()
    processPool = getProcessPoolExecutor()

def tearDownModule():
    processPool.shutdown()
    noRetryDelay.stop()

INVALID_FILE = "C:\\does\\not\\exist" if sys.platform == "win32" else "/does/not/exist/"

def makeFileUrl(fn):
    if sys.platform == "win32":
        return "file:///" + fn.replace("\\", "/")
    else:
        return "file://" + fn

def escapeMirrorFileName(fn):
    return os.path.abspath(fn).replace('\\', '\\\\')

# Use reserved characters in the password to verify the proper escaping.
USERNAME = "bob"
PASSWORD = "p@ss:w/rd"

def makeHttpUrl(port, path, username=USERNAME, password=PASSWORD):
    return "http://{}:{}@127.0.0.1:{}/{}".format(urlquote(username, safe=''),
        urlquote(password, safe=''), port, path)

class DummyPackage:
    def getName(self):
        return "dummy"
    def getStack(self):
        return [ "a", "b" ]

class DummyStep:
    def getPackage(self):
        return DummyPackage()

class TemporaryWorkspace:
    def __enter__(self):
        self.tmpDir = tempfile.TemporaryDirectory()
        ws = os.path.join(self.tmpDir.name, "workspace")
        os.makedirs(ws)
        return ws
    def __exit__(self, exception_type, exception_value, exception_traceback):
        self.tmpDir.cleanup()

class UrlScmExecutor:

    def invokeScm(self, workspace, scm, switch=False, oldScm=None, workspaceCreated=False, executor=None):
        # An executor passed by the caller is shut down here. The shared process
        # pool is shut down by tearDownModule().
        ownExecutor = executor is not None
        if not ownExecutor:
            executor = processPool
        try:
            spec = MagicMock(workspaceWorkspacePath=workspace, envWhiteList=set())
            invoker = Invoker(spec, False, True, True, True, True, False,
                              executor=executor)
            if switch:
                runInEventLoop(scm.switch(invoker, oldScm))
            else:
                runInEventLoop(scm.invoke(invoker, workspaceCreated))
        finally:
            if ownExecutor:
                executor.shutdown()

    def createUrlScm(self, spec = {}, preMirrors=[], fallbackMirrors=[],
                     defaultFileMode=None, separateDownload=True):
        s = {
            'scm' : 'url',
            'url' : self.url,
            'recipe' : "foo.yaml#0",
            '__source' : "Recipe foo"
        }
        s.update(spec)
        return UrlScm(s, preMirrors=preMirrors, fallbackMirrors=fallbackMirrors,
                      defaultFileMode=defaultFileMode, separateDownload=separateDownload)

class UrlScmTest(UrlScmExecutor):

    @classmethod
    def setUpClass(cls):
        cls.__repodir = tempfile.TemporaryDirectory()
        cls.dir = cls.__repodir.name
        cls.fn = "test.txt"
        cls.path = os.path.join(cls.__repodir.name, cls.fn)
        cls.url = makeFileUrl(cls.path)

        with open(cls.path, "w") as f:
            f.write("Hello world!")

        with open(cls.path, "rb") as f:
            d = hashlib.sha1()
            d.update(f.read())
            cls.urlSha1 = asHexStr(d.digest())

        with open(cls.path, "rb") as f:
            d = hashlib.sha256()
            d.update(f.read())
            cls.urlSha256 = asHexStr(d.digest())

        with open(cls.path, "rb") as f:
            d = hashlib.sha512()
            d.update(f.read())
            cls.urlSha512 = asHexStr(d.digest())

    @classmethod
    def tearDownClass(cls):
        cls.__repodir.cleanup()

    def assertContent(self, fn):
        with open(fn, "rb") as f:
            d = hashlib.sha1()
            d.update(f.read())
        self.assertEqual(self.urlSha1, asHexStr(d.digest()))

    def assertMode(self, fn, mode=(0o666 if isWindows() else 0o600)):
        fm = stat.S_IMODE(os.lstat(fn).st_mode)
        self.assertEqual(fm, mode)

class TestLiveBuildId(UrlScmTest, TestCase):

    def callCalcLiveBuildId(self, scm):
        with TemporaryWorkspace() as workspace:
            self.invokeScm(workspace, scm)
            return scm.calcLiveBuildId(workspace)

    def testHasLiveBuildId(self):
        """Only with digest we have live-build-ids"""
        s = self.createUrlScm()
        self.assertFalse(s.hasLiveBuildId())
        s = self.createUrlScm({'digestSHA1' : self.urlSha1})
        self.assertTrue(s.hasLiveBuildId())
        s = self.createUrlScm({'digestSHA256' : self.urlSha256})
        self.assertTrue(s.hasLiveBuildId())
        s = self.createUrlScm({'digestSHA512' : self.urlSha512})
        self.assertTrue(s.hasLiveBuildId())

    def testPredictLiveBildId(self):
        """Predict live-build-id"""
        s = self.createUrlScm()
        self.assertEqual(runInEventLoop(s.predictLiveBuildId(DummyStep())), None)
        s = self.createUrlScm({'digestSHA1' : self.urlSha1})
        self.assertEqual(runInEventLoop(s.predictLiveBuildId(DummyStep())), bytes.fromhex(self.urlSha1))
        s = self.createUrlScm({'digestSHA256' : self.urlSha256})
        self.assertEqual(runInEventLoop(s.predictLiveBuildId(DummyStep())), bytes.fromhex(self.urlSha256))
        s = self.createUrlScm({'digestSHA512' : self.urlSha512})
        self.assertEqual(runInEventLoop(s.predictLiveBuildId(DummyStep())), bytes.fromhex(self.urlSha512))

    def testCalcLiveBuildId(self):
        s = self.createUrlScm()
        self.assertEqual(self.callCalcLiveBuildId(s), None)
        s = self.createUrlScm({'digestSHA1' : self.urlSha1})
        self.assertEqual(self.callCalcLiveBuildId(s), bytes.fromhex(self.urlSha1))
        s = self.createUrlScm({'digestSHA256' : self.urlSha256})
        self.assertEqual(self.callCalcLiveBuildId(s), bytes.fromhex(self.urlSha256))
        s = self.createUrlScm({'digestSHA512' : self.urlSha512})
        self.assertEqual(self.callCalcLiveBuildId(s), bytes.fromhex(self.urlSha512))

class TestWindowsPaths(TestCase):
    """The URL SCM supports fully qualified paths on Windows too."""

    @patch('sys.platform', "win32")
    def testValidDrive(self):
        from bob.scm.url import parseUrl
        self.assertEqual(parseUrl(r"C:\tmp.txt").path, r"C:\tmp.txt")
        self.assertEqual(parseUrl(r"C:/tmp.txt").path, r"C:\tmp.txt")

        self.assertEqual(parseUrl(r"file:///C:\tmp.txt").path, r"C:\tmp.txt")
        self.assertEqual(parseUrl(r"file:///C:/tmp.txt").path, r"C:\tmp.txt")

    @patch('sys.platform', "win32")
    def testValidUNC(self):
        from bob.scm.url import parseUrl
        self.assertEqual(parseUrl(r"\\server\path").path, r"\\server\path")
        self.assertEqual(parseUrl(r"file:///\\server\path").path, r"\\server\path")

    @patch('sys.platform', "win32")
    def testInvalid(self):
        from bob.scm.url import parseUrl
        with self.assertRaises(ValueError):
            parseUrl(r"C:tmp.txt") # Drive relative
        with self.assertRaises(ValueError):
            parseUrl(r"tmp.txt") # current drive relative
        with self.assertRaises(ValueError):
            parseUrl(r"\tmp.txt") # absolute path on current drive
        with self.assertRaises(ValueError):
            parseUrl(r"/tmp.txt") # ditto
        with self.assertRaises(ValueError):
            parseUrl(r"file:///C:tmp.txt") # Drive relative
        with self.assertRaises(ValueError):
            parseUrl(r"file:///tmp.txt") # absolute path on current drive
        with self.assertRaises(ValueError):
            parseUrl(r"file:///\tmp.txt") # absolute on current drive

    @patch('sys.platform', "win32")
    def testFileName(self):
        """fileName deduction on Windows must work with \\ too"""
        s = {
            'scm' : 'url',
            'url' : "C:/X/Y/my-pkg.zip",
            'recipe' : "foo.yaml#0",
            '__source' : "Recipe foo",
        }
        self.assertEqual(UrlScm(s).getProperties(False)["fileName"], "my-pkg.zip")

        s["url"] = r"C:\X\Y\my-pkg.zip"
        self.assertEqual(UrlScm(s).getProperties(False)["fileName"], "my-pkg.zip")

class TestSpecs(UrlScmTest, TestCase):

    url = "/does/not/exist"

    def testInvalidSHA1(self):
        """Invalid SHA1 digest is rejected"""
        with self.assertRaises(ParseError):
            self.createUrlScm({ "digestSHA1" : "invalid" })

    def testInvalidSHA256(self):
        """Invalid SHA256 digest is rejected"""
        with self.assertRaises(ParseError):
            self.createUrlScm({ "digestSHA256" : "invalid" })

    def testInvalidSHA512(self):
        """Invalid SHA512 digest is rejected"""
        with self.assertRaises(ParseError):
            self.createUrlScm({ "digestSHA512" : "invalid" })

class TestDigestMatch(UrlScmTest, TestCase):

    def testSHA1Match(self):
        scm = self.createUrlScm({ "digestSHA1" : self.urlSha1 })
        with TemporaryWorkspace() as workspace:
            self.invokeScm(workspace, scm)

    def testSHA1Mismatch(self):
        scm = self.createUrlScm({ "digestSHA1" : "0"*40 })
        with TemporaryWorkspace() as workspace:
            with self.assertRaises(InvocationError):
                self.invokeScm(workspace, scm)

    def testSHA256Match(self):
        scm = self.createUrlScm({ "digestSHA256" : self.urlSha256 })
        with TemporaryWorkspace() as workspace:
            self.invokeScm(workspace, scm)

    def testSHA256Mismatch(self):
        scm = self.createUrlScm({ "digestSHA256" : "0"*64 })
        with TemporaryWorkspace() as workspace:
            with self.assertRaises(InvocationError):
                self.invokeScm(workspace, scm)

    def testSHA512Match(self):
        scm = self.createUrlScm({ "digestSHA512" : self.urlSha512 })
        with TemporaryWorkspace() as workspace:
            self.invokeScm(workspace, scm)

    def testSHA512Mismatch(self):
        scm = self.createUrlScm({ "digestSHA512" : "0"*128 })
        with TemporaryWorkspace() as workspace:
            with self.assertRaises(InvocationError):
                self.invokeScm(workspace, scm)

class TestDownloads(UrlScmTest, TestCase):

    def testDownload(self):
        """Simple download via HTTP"""
        with HttpServerMock(self.dir) as srv:
            scm = self.createUrlScm({
                "url" : "http://127.0.0.1:{}/test.txt".format(srv.port),
            })
            with TemporaryWorkspace() as workspace:
                self.invokeScm(workspace, scm)
                fn = os.path.join(workspace, "test.txt")
                self.assertContent(fn)
                self.assertMode(fn)

    def testDownloadAgain(self):
        """Download existing file again. Should not transfer the file again"""
        with HttpServerMock(self.dir) as srv:
            scm = self.createUrlScm({
                "url" : "http://127.0.0.1:{}/test.txt".format(srv.port),
            })
            with TemporaryWorkspace() as workspace:
                fn = os.path.join(workspace, "test.txt")
                self.invokeScm(workspace, scm)
                self.assertContent(fn)
                self.assertMode(fn)
                fs1 = os.stat(fn)
                self.invokeScm(workspace, scm)
                fs2 = os.stat(fn)

        # Only compare mtime and ctime because atime is updated even by
        # open()+fstat() on Windows.
        self.assertEqual(fs1.st_mtime_ns, fs2.st_mtime_ns)
        self.assertEqual(fs1.st_ctime_ns, fs2.st_ctime_ns)

    def testDownloadRetry(self):
        """Test HTTP retry"""
        with HttpServerMock(self.dir, retries=1) as srv:
            scm = self.createUrlScm({
                "url" : "http://127.0.0.1:{}/test.txt".format(srv.port),
                "retries" : 2
            })
            with TemporaryWorkspace() as workspace:
                self.invokeScm(workspace, scm)
                self.assertContent(os.path.join(workspace, "test.txt"))

    def testDownloadRetryFailing(self):
        """Test HTTP retry"""
        with HttpServerMock(self.dir, retries=2) as srv:
            scm = self.createUrlScm({
                "url" : "http://127.0.0.1:{}/test.txt".format(srv.port),
                "retries" : 1
            })
            with TemporaryWorkspace() as workspace:
                with self.assertRaises(InvocationError):
                    self.invokeScm(workspace, scm)


    def testDownloadNotExisting(self):
        """Try to download an invalid file -> 404"""
        with HttpServerMock(self.dir) as srv:
            scm = self.createUrlScm({
                "url" : "http://127.0.0.1:{}/invalid.txt".format(srv.port),
            })
            with TemporaryWorkspace() as workspace:
                with self.assertRaises(InvocationError):
                    self.invokeScm(workspace, scm)

    def testNoResponse(self):
        """Remote server does not send a response."""
        with HttpServerMock(self.dir, noResponse=True) as srv:
            scm = self.createUrlScm({
                "url" : "http://127.0.0.1:{}/test.txt".format(srv.port),
            })
            with TemporaryWorkspace() as workspace:
                with self.assertRaises(InvocationError):
                    self.invokeScm(workspace, scm)

    @patch('signal.signal')
    def testDownloadDiskFull(self, signalMock):
        """Full disk directly terminates downloads"""
        tmp = MagicMock()
        tmp.write.side_effect = OSError(errno.ENOSPC, "Disk full")
        openMock = MagicMock(return_value=contextlib.nullcontext(enter_result=tmp))

        with (HttpServerMock(self.dir)  as srv,
              TemporaryWorkspace()      as workspace,
              patch('bob.scm.url.open', openMock, create=True)):
            scm = self.createUrlScm({
                "url" : "http://127.0.0.1:{}/test.txt".format(srv.port),
                "retries" : 3
            })

            with self.assertRaises(InvocationError):
                self.invokeScm(workspace, scm, executor=concurrent.futures.ThreadPoolExecutor())

            # The download was really attempted and not retried
            tmp.write.assert_called_once()
            self.assertEqual(srv.getRequests, 1)

            # No temporary file or directory must be left behind
            self.assertEqual(os.listdir(workspace), [])

    def testDownloadCredentials(self):
        """Download with HTTP basic authentication credentials in the URL"""
        with HttpServerMock(self.dir, username=USERNAME, password=PASSWORD) as srv:
            scm = self.createUrlScm({
                "url" : makeHttpUrl(srv.port, "test.txt"),
            })
            with TemporaryWorkspace() as workspace:
                self.invokeScm(workspace, scm)
                self.assertContent(os.path.join(workspace, "test.txt"))

    def testDownloadWrongCredentials(self):
        """Download with wrong credentials fails"""
        with HttpServerMock(self.dir, username=USERNAME, password=PASSWORD) as srv:
            scm = self.createUrlScm({
                "url" : makeHttpUrl(srv.port, "test.txt", password="wrong"),
            })
            with TemporaryWorkspace() as workspace:
                with self.assertRaises(InvocationError):
                    self.invokeScm(workspace, scm)

            self.assertEqual(srv.getRequests, 1, "URL SCM does not retry on disk full errors")

    def testDownloadInterruptedVerification(self):
        """No unverified file is left if interrupted during verification"""
        with HttpServerMock(self.dir) as srv:
            scm = self.createUrlScm({
                "url" : "http://localhost:{}/test.txt".format(srv.port),
                "digestSHA1" : self.urlSha1,
            })
            with TemporaryWorkspace() as workspace:
                with patch.object(UrlScm, "_UrlScm__verifyDigests",
                                  side_effect=KeyboardInterrupt):
                    with self.assertRaises(KeyboardInterrupt):
                        self.invokeScm(workspace, scm)
                self.assertEqual(os.listdir(workspace), [])

    def testCopyInterruptedVerification(self):
        """No unverified local file is left if interrupted during verification"""
        scm = self.createUrlScm({ "digestSHA1" : self.urlSha1 })
        with TemporaryWorkspace() as workspace:
            with patch.object(UrlScm, "_UrlScm__verifyDigests",
                              side_effect=KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):
                    self.invokeScm(workspace, scm)
            self.assertEqual(os.listdir(workspace), [])

class TestGzipExtraction(UrlScmExecutor, TestCase):

    @classmethod
    def setUpClass(cls):
        cls.__repodir = tempfile.TemporaryDirectory()
        cls.dir = cls.__repodir.name

        src = os.path.join(cls.dir, "src")
        os.mkdir(src)

        with open(os.path.join(src, "test.txt"), "w") as f:
            f.write("Hello world!")

        cls.tarGzFile = os.path.join(cls.dir, "test.tar.gz")
        subprocess.run(["tar", "-C", cls.dir, "-zcf", "test.tar.gz", "src"],
            cwd=cls.dir, check=True)
        with open(cls.tarGzFile, "rb") as f:
            cls.tarGzDigestSha1 = hashlib.sha1(f.read()).digest().hex()

        cls.gzFile = os.path.join(cls.dir, "test.txt.gz")
        subprocess.run("gzip -k src/test.txt && mv src/test.txt.gz .",
            shell=True, cwd=cls.dir, check=True)
        with open(cls.gzFile, "rb") as f:
            cls.gzDigestSha256 = hashlib.sha256(f.read()).digest().hex()

    @classmethod
    def tearDownClass(cls):
        cls.__repodir.cleanup()

    def createUrlScm(self, spec = {}):
        s = {
            'scm' : 'url',
            'recipe' : "foo.yaml#0",
            '__source' : "Recipe foo",
        }
        s.update(spec)
        return UrlScm(s)

    def assertExists(self, fn):
        self.assertTrue(os.path.exists(fn), "file "+fn+" does not exist")

    def assertNotExists(self, fn):
        self.assertFalse(os.path.exists(fn), "file "+fn+" does exist")

    def testTarGz(self):
        scm = self.createUrlScm({
            "url" : self.tarGzFile,
            "digestSHA1" : self.tarGzDigestSha1,
        })
        with TemporaryWorkspace() as workspace:
            self.invokeScm(workspace, scm)
            self.assertExists(os.path.join(workspace, "src", "test.txt"))

    def testTarGzStripComponents(self):
        scm = self.createUrlScm({
            "url" : self.tarGzFile,
            "digestSHA1" : self.tarGzDigestSha1,
            "stripComponents" : 1,
        })
        with TemporaryWorkspace() as workspace:
            self.invokeScm(workspace, scm)
            self.assertNotExists(os.path.join(workspace, "src"))
            self.assertExists(os.path.join(workspace, "test.txt"))

    @patch("bob.scm.url.isWin32", True)
    def testTarGzNative(self):
        """Python tarfile extraction as used on Windows"""
        scm = self.createUrlScm({
            "url" : self.tarGzFile,
            "digestSHA1" : self.tarGzDigestSha1,
        })
        with TemporaryWorkspace() as workspace:
            self.invokeScm(workspace, scm)
            self.assertExists(os.path.join(workspace, "src", "test.txt"))

    @patch("bob.scm.url.isWin32", True)
    def testTarNativeFilter(self):
        """Python tarfile extraction applies Bob's extraction filter"""
        with tempfile.TemporaryDirectory() as tmp:
            evil = os.path.join(tmp, "evil.tar")
            with tarfile.open(evil, "w") as tar:
                data = b"PWNED"
                ti = tarfile.TarInfo("../escaped.txt")
                ti.size = len(data)
                tar.addfile(ti, io.BytesIO(data))
            scm = self.createUrlScm({ "url" : evil })
            with TemporaryWorkspace() as workspace:
                with self.assertRaises(InvocationError) as cm:
                    self.invokeScm(workspace, scm)
                self.assertIn("outside of destination", cm.exception.what)
                self.assertNotExists(os.path.join(workspace, "..", "escaped.txt"))
                self.assertNotExists(os.path.join(workspace, ".evil.tar.extracted"))

    def testTarGzNoExtract(self):
        scm = self.createUrlScm({
            "url" : self.tarGzFile,
            "digestSHA1" : self.tarGzDigestSha1,
            "extract" : False,
        })
        with TemporaryWorkspace() as workspace:
            self.invokeScm(workspace, scm)
            self.assertExists(os.path.join(workspace, "test.tar.gz"))
            self.assertNotExists(os.path.join(workspace, "src"))
            self.assertNotExists(os.path.join(workspace, "src", "test.txt"))

    @skipIf(sys.platform == "win32", "gunzip missing on Windows")
    def testGz(self):
        scm = self.createUrlScm({
            "url" : self.gzFile,
            "digestSHA256" : self.gzDigestSha256,
        })
        with TemporaryWorkspace() as workspace:
            self.invokeScm(workspace, scm)
            self.assertExists(os.path.join(workspace, "test.txt.gz"))
            self.assertExists(os.path.join(workspace, "test.txt"))

    @skipIf(sys.platform == "win32", "gunzip missing on Windows")
    def testGzDoubleInvocation(self):
        """Invoking the SCM twice does not touch the extracted file"""
        scm = self.createUrlScm({
            "url" : self.gzFile,
            "digestSHA256" : self.gzDigestSha256,
        })
        with TemporaryWorkspace() as workspace:
            self.invokeScm(workspace, scm)

            test_txt_gz = os.path.join(workspace, "test.txt.gz")
            test_txt = os.path.join(workspace, "test.txt")
            with open(test_txt_gz, "rb") as f:
                self.assertEqual(self.gzDigestSha256,
                                 hashlib.sha256(f.read()).digest().hex())
            with open(test_txt, "r") as f:
                self.assertEqual("Hello world!", f.read())
            first_txt_gz_ts = os.stat(test_txt_gz).st_mtime_ns
            first_txt_ts = os.stat(test_txt).st_mtime_ns

            self.invokeScm(workspace, scm)
            with open(test_txt_gz, "rb") as f:
                self.assertEqual(self.gzDigestSha256,
                                 hashlib.sha256(f.read()).digest().hex())
            with open(test_txt, "r") as f:
                self.assertEqual("Hello world!", f.read())
            self.assertEqual(first_txt_gz_ts, os.stat(test_txt_gz).st_mtime_ns)
            self.assertEqual(first_txt_ts, os.stat(test_txt).st_mtime_ns)


    def testGzStripComponentsNotSupported(self):
        scm = self.createUrlScm({
            "url" : self.gzFile,
            "digestSHA256" : self.gzDigestSha256,
            "stripComponents" : 1,
        })
        with TemporaryWorkspace() as workspace:
            with self.assertRaises(BuildError):
                self.invokeScm(workspace, scm)


class TestMirrors(UrlScmTest, TestCase):

    def assertExists(self, fn):
        self.assertTrue(os.path.exists(fn), "file "+fn+" does not exist")

    def assertNotExists(self, fn):
        self.assertFalse(os.path.exists(fn), "file "+fn+" does exist")

    def testFileMirrorFailed(self):
        """A missing file in a local mirror is tolerated"""
        scm = self.createUrlScm(
            { "digestSHA1" : self.urlSha1 },
            preMirrors=[ { 'scm' : 'url',
                           'url' : r".+",
                           'mirror' : escapeMirrorFileName("/does/not/exist"),
                         }
                       ])

        with TemporaryWorkspace() as workspace:
            self.invokeScm(workspace, scm)

    def testHttpMirrorFailed(self):
        """A missing file in an HTTP mirror is tolerated"""
        with tempfile.TemporaryDirectory() as mirror:
            with HttpServerMock(mirror) as srv:
                scm = self.createUrlScm(
                    { "digestSHA1" : self.urlSha1 },
                    preMirrors = [{
                        "scm" : "url",
                        "url" : r".*/(.*)",
                        "mirror" : r"http://127.0.0.1:{}/\1".format(srv.port),
                    }]
                )
                with TemporaryWorkspace() as workspace:
                    self.invokeScm(workspace, scm)

                self.assertEqual(0, srv.headRequests)
                self.assertEqual(1, srv.getRequests)
                self.assertEqual(0, srv.putRequests)

    def testNoMirrorsIfIndeterministic(self):
        """Mirrors are only consulted for deterministic SCMs"""
        with tempfile.TemporaryDirectory() as mirror:
            with HttpServerMock(mirror) as srv:
                scm = self.createUrlScm(
                    preMirrors = [{
                        "scm" : "url",
                        "url" : r".*/(.*)",
                        "mirror" : r"http://127.0.0.1:{}/\1".format(srv.port),
                        "upload" : True,
                    }]
                )
                with TemporaryWorkspace() as workspace:
                    self.invokeScm(workspace, scm)

                self.assertEqual(0, srv.getRequests)
                self.assertEqual(0, srv.putRequests)

    def testPreMirrorFileUsed(self):
        """Test that pre-mirror is used before looking at primary URL"""
        with tempfile.TemporaryDirectory() as mirror:
            mirrorFile = os.path.join(mirror, "mirror.txt")
            shutil.copy(self.path, mirrorFile)

            # Make sure to fail if primary URL is used
            rogueFile = os.path.join(mirror, "evil.txt")
            with open(rogueFile, "w") as f:
                f.write("bad")

            scm = self.createUrlScm(
                { "url" : makeFileUrl(rogueFile),
                  "digestSHA1" : self.urlSha1 },
                preMirrors=[ { 'scm' : 'url',
                               'url' : r".+",
                               'mirror' : escapeMirrorFileName(mirrorFile),
                             }
                           ])

            with TemporaryWorkspace() as workspace:
                self.invokeScm(workspace, scm)
                self.assertExists(os.path.join(workspace, "evil.txt"))

    def testFallbackMirrorFileUsed(self):
        """Test that fallback mirror is used in case primary URL is unavailable."""
        with tempfile.TemporaryDirectory() as mirror:
            shutil.copy(self.path, os.path.join(mirror, self.fn))

            scm = self.createUrlScm(
                { "url" : makeFileUrl(os.path.join(INVALID_FILE, self.fn)),
                  "digestSHA1" : self.urlSha1 },
                fallbackMirrors=[ { 'scm' : 'url',
                                    'url' : r".*/(.*)",
                                    'mirror' : escapeMirrorFileName(mirror) + r"/\1",
                                  }
                                ])

            with TemporaryWorkspace() as workspace:
                self.invokeScm(workspace, scm)
                self.assertExists(os.path.join(workspace, self.fn))

    def testHttpMirrorUsed(self):
        """Test HTTP mirror"""
        with tempfile.TemporaryDirectory() as mirror:
            shutil.copy(self.path, os.path.join(mirror, self.fn))
            with HttpServerMock(mirror) as srv:
                scm = self.createUrlScm(
                    { "url" : makeFileUrl(os.path.join(INVALID_FILE, self.fn)),
                      "digestSHA1" : self.urlSha1, },
                    preMirrors = [{
                        "scm" : "url",
                        "url" : r".*/(.*)",
                        "mirror" : r"http://127.0.0.1:{}/\1".format(srv.port),
                    }]
                )
                with TemporaryWorkspace() as workspace:
                    self.invokeScm(workspace, scm)

    def testGracefulMirrorFallback(self):
        """A failing mirror is ignored and the next mirror is used"""
        with tempfile.TemporaryDirectory() as m:
            firstMirror = os.path.join(m, "first")
            firstMirrorPath = os.path.join(firstMirror, self.fn)
            os.makedirs(firstMirror)
            secondMirror = os.path.join(m, "second")
            secondMirrorPath = os.path.join(secondMirror, self.fn)
            os.makedirs(secondMirror)

            with HttpServerMock(firstMirror, noResponse=True) as m1:
                with HttpServerMock(secondMirror) as m2:
                    scm = self.createUrlScm(
                        { "digestSHA1" : self.urlSha1 },
                        preMirrors=[
                            {
                                'scm' : 'url',
                                'url' : r".*/(.*)",
                                'mirror' : r"http://127.0.0.1:{}/\1".format(m1.port),
                            },
                            {
                                'scm' : 'url',
                                'url' : r".*/(.*)",
                                'mirror' : r"http://127.0.0.1:{}/\1".format(m2.port),
                                'upload' : True,
                            }
                        ],
                    )

                    with TemporaryWorkspace() as workspace:
                        self.invokeScm(workspace, scm)

                    self.assertEqual(1, m1.getRequests)
                    self.assertEqual(0, m1.putRequests)
                    self.assertEqual(1, m2.getRequests)
                    self.assertEqual(1, m2.putRequests)

            self.assertNotExists(firstMirrorPath)
            self.assertExists(secondMirrorPath)

    def testHttpMirrorUpload(self):
        """If requrested, a HTTP mirror is filled"""
        with tempfile.TemporaryDirectory() as mirror:
            mirrorPath = os.path.join(mirror, self.fn)
            self.assertNotExists(mirrorPath)

            with HttpServerMock(mirror) as srv:
                scm = self.createUrlScm(
                    { "digestSHA1" : self.urlSha1 },
                    preMirrors = [{
                        "scm" : "url",
                        "url" : r".*/(.*)",
                        "mirror" : r"http://127.0.0.1:{}/\1".format(srv.port),
                        "upload" : True,
                    }]
                )
                with TemporaryWorkspace() as workspace:
                    self.invokeScm(workspace, scm)

            self.assertExists(mirrorPath)
            self.assertContent(mirrorPath)

    def testHttpMirrorUploadRetry(self):
        """A HTTP mirror upload is retried if configured"""
        with tempfile.TemporaryDirectory() as mirror:
            mirrorPath = os.path.join(mirror, self.fn)
            self.assertNotExists(mirrorPath)

            with HttpServerMock(mirror, retries=1) as srv:
                scm = self.createUrlScm(
                    {
                        "digestSHA1" : self.urlSha1,
                        "retries" : 2,
                    },
                    fallbackMirrors = [{
                        "scm" : "url",
                        "url" : r".*/(.*)",
                        "mirror" : r"http://127.0.0.1:{}/\1".format(srv.port),
                        "upload" : True,
                    }]
                )
                with TemporaryWorkspace() as workspace:
                    self.invokeScm(workspace, scm)

                self.assertEqual(2, srv.putRequests)

            self.assertExists(mirrorPath)
            self.assertContent(mirrorPath)

    def testHttpMirrorUploadSubdir(self):
        """Missing parent directories on a HTTP mirror are created"""
        with tempfile.TemporaryDirectory() as mirror:
            mirrorPath = os.path.join(mirror, "sub", "dir", self.fn)
            self.assertNotExists(mirrorPath)

            with HttpServerMock(mirror) as srv:
                scm = self.createUrlScm(
                    { "digestSHA1" : self.urlSha1 },
                    fallbackMirrors = [{
                        "scm" : "url",
                        "url" : r".*/(.*)",
                        "mirror" : r"http://127.0.0.1:{}/sub/dir/\1".format(srv.port),
                        "upload" : True,
                    }]
                )
                with TemporaryWorkspace() as workspace:
                    self.invokeScm(workspace, scm)

                self.assertEqual(1, srv.putRequests)

            self.assertExists(mirrorPath)
            self.assertContent(mirrorPath)

    def testHttpMirrorUploadError(self):
        """A failed upload to a HTTP mirror fails the build"""
        with tempfile.TemporaryDirectory() as mirror:
            with HttpServerMock(mirror, noResponse=True) as srv:
                scm = self.createUrlScm(
                    { "digestSHA1" : self.urlSha1 },
                    fallbackMirrors = [{
                        "scm" : "url",
                        "url" : r".*/(.*)",
                        "mirror" : r"http://127.0.0.1:{}/\1".format(srv.port),
                        "upload" : True,
                    }]
                )
                with TemporaryWorkspace() as workspace:
                    with self.assertRaises(InvocationError):
                        self.invokeScm(workspace, scm)

    def testHttpMirrorUploadIgnoreErrors(self):
        """A failed upload to a HTTP mirror can be ignored"""
        with tempfile.TemporaryDirectory() as mirror:
            mirrorPath = os.path.join(mirror, self.fn)
            with HttpServerMock(mirror, noResponse=True) as srv:
                scm = self.createUrlScm(
                    { "digestSHA1" : self.urlSha1 },
                    fallbackMirrors = [{
                        "scm" : "url",
                        "url" : r".*/(.*)",
                        "mirror" : r"http://127.0.0.1:{}/\1".format(srv.port),
                        "upload" : True,
                        "ignoreUploadErrors" : True,
                    }]
                )
                with TemporaryWorkspace() as workspace:
                    self.invokeScm(workspace, scm)
                    self.assertContent(os.path.join(workspace, self.fn))

                self.assertEqual(1, srv.putRequests)

            self.assertNotExists(mirrorPath)

    def testFileMirrorUploadError(self):
        """A failed upload to a local mirror fails the build"""
        with tempfile.TemporaryDirectory() as mirror:
            # Parent "directory" is a file -> upload must fail
            blocker = os.path.join(mirror, "blocker")
            with open(blocker, "w") as f:
                pass
            scm = self.createUrlScm(
                { "digestSHA1" : self.urlSha1 },
                fallbackMirrors = [{
                    "scm" : "url",
                    "url" : r".*/(.*)",
                    "mirror" : escapeMirrorFileName(blocker) + r"/\1",
                    "upload" : True,
                }]
            )
            with TemporaryWorkspace() as workspace:
                with self.assertRaises(InvocationError):
                    self.invokeScm(workspace, scm)

    def testFileMirrorUploadIgnoreErrors(self):
        """A failed upload to a local mirror can be ignored"""
        with tempfile.TemporaryDirectory() as mirror:
            # Parent "directory" is a file -> upload must fail
            blocker = os.path.join(mirror, "blocker")
            with open(blocker, "w") as f:
                pass
            scm = self.createUrlScm(
                { "digestSHA1" : self.urlSha1 },
                fallbackMirrors = [{
                    "scm" : "url",
                    "url" : r".*/(.*)",
                    "mirror" : escapeMirrorFileName(blocker) + r"/\1",
                    "upload" : True,
                    "ignoreUploadErrors" : True,
                }]
            )
            with TemporaryWorkspace() as workspace:
                self.invokeScm(workspace, scm)
                self.assertContent(os.path.join(workspace, self.fn))

    def testHttpMirrorUploadCredentials(self):
        """A HTTP mirror with credentials in the URL is filled"""
        with tempfile.TemporaryDirectory() as mirror:
            mirrorPath = os.path.join(mirror, self.fn)
            self.assertNotExists(mirrorPath)

            with HttpServerMock(mirror, username=USERNAME, password=PASSWORD) as srv:
                scm = self.createUrlScm(
                    { "digestSHA1" : self.urlSha1 },
                    fallbackMirrors = [{
                        "scm" : "url",
                        "url" : r".*/(.*)",
                        "mirror" : makeHttpUrl(srv.port, r"\1"),
                        "upload" : True,
                    }]
                )
                with TemporaryWorkspace() as workspace:
                    self.invokeScm(workspace, scm)

                self.assertEqual(1, srv.headRequests)
                self.assertEqual(1, srv.putRequests)

            self.assertExists(mirrorPath)
            self.assertContent(mirrorPath)

    def testHttpMirrorUploadWrongCredentials(self):
        """Uploading to a HTTP mirror with wrong credentials fails"""
        with tempfile.TemporaryDirectory() as mirror:
            mirrorPath = os.path.join(mirror, self.fn)

            with HttpServerMock(mirror, username=USERNAME, password=PASSWORD) as srv:
                scm = self.createUrlScm(
                    { "digestSHA1" : self.urlSha1 },
                    fallbackMirrors = [{
                        "scm" : "url",
                        "url" : r".*/(.*)",
                        "mirror" : makeHttpUrl(srv.port, r"\1", password="wrong"),
                        "upload" : True,
                    }]
                )
                with TemporaryWorkspace() as workspace:
                    with self.assertRaises(InvocationError):
                        self.invokeScm(workspace, scm)

            self.assertNotExists(mirrorPath)

    def testHttpMirrorNoReplaceExisting(self):
        """Existing files on an HTTP mirror are not replaced"""
        with tempfile.TemporaryDirectory() as mirror:
            mirrorPath = os.path.join(mirror, self.fn)
            shutil.copy(self.path, mirrorPath)
            with HttpServerMock(mirror) as srv:
                scm = self.createUrlScm(
                    { "digestSHA1" : self.urlSha1 },
                    fallbackMirrors = [{
                        "scm" : "url",
                        "url" : r".*/(.*)",
                        "mirror" : r"http://127.0.0.1:{}/\1".format(srv.port),
                        "upload" : True,
                    }]
                )
                with TemporaryWorkspace() as workspace:
                    self.invokeScm(workspace, scm)

                self.assertEqual(1, srv.headRequests)
                self.assertEqual(0, srv.getRequests)
                self.assertEqual(0, srv.putRequests)

            self.assertContent(mirrorPath)

    def testUploadIfDownloadedFromMirror(self):
        """Mirrors are uploaded if downloaded from another mirror"""
        with tempfile.TemporaryDirectory() as m:
            firstMirror = os.path.join(m, "first")
            firstMirrorPath = os.path.join(firstMirror, self.fn)
            os.makedirs(firstMirror)
            secondMirror = os.path.join(m, "second")
            secondMirrorPath = os.path.join(secondMirror, self.fn)
            os.makedirs(secondMirror)

            shutil.copy(self.path, firstMirrorPath)
            self.assertExists(firstMirrorPath)
            self.assertNotExists(secondMirrorPath)

            scm = self.createUrlScm(
                { "digestSHA1" : self.urlSha1 },
                preMirrors=[{
                    'scm' : 'url',
                    'url' : r".*/(.*)",
                    'mirror' : escapeMirrorFileName(firstMirror) + r"/\1",
                    'upload' : True,
                }],
                fallbackMirrors=[{
                    'scm' : 'url',
                    'url' : r".*/(.*)",
                    'mirror' : escapeMirrorFileName(secondMirror) + r"/\1",
                    'upload' : True,
                }],
            )

            with TemporaryWorkspace() as workspace:
                self.invokeScm(workspace, scm)

            self.assertExists(secondMirrorPath)

    def testRogueMirrorFallback(self):
        """Broken files on mirrors are skipped and the next URL is tried"""
        with tempfile.TemporaryDirectory() as mirror:
            mirrorPath = os.path.join(mirror, self.fn)
            with open(mirrorPath, "w") as f:
                f.write("bad")
            scm = self.createUrlScm(
                { "digestSHA1" : self.urlSha1 },
                preMirrors=[ { 'scm' : 'url',
                               'url' : r".*/(.*)",
                               'mirror' : escapeMirrorFileName(mirror) + r"/\1",
                             }
                           ])

            with TemporaryWorkspace() as workspace:
                self.invokeScm(workspace, scm)
                self.assertContent(os.path.join(workspace, self.fn))

    def testRogueMirrorFails(self):
        """Broken files on mirrors fail the build if no other URL works"""
        with tempfile.TemporaryDirectory() as mirror:
            mirrorPath = os.path.join(mirror, self.fn)
            with open(mirrorPath, "w") as f:
                f.write("bad")
            scm = self.createUrlScm(
                { "url" : makeFileUrl(os.path.join(INVALID_FILE, self.fn)),
                  "digestSHA1" : self.urlSha1 },
                preMirrors=[ { 'scm' : 'url',
                               'url' : r".*/(.*)",
                               'mirror' : escapeMirrorFileName(mirror) + r"/\1",
                             }
                           ])

            with TemporaryWorkspace() as workspace:
                with self.assertRaises(InvocationError):
                    self.invokeScm(workspace, scm)
                # The broken file must not be kept in the workspace
                self.assertNotExists(os.path.join(workspace, self.fn))

    def testRogueHttpMirrorFallback(self):
        """Broken files on HTTP mirrors are skipped and the next URL is tried"""
        with tempfile.TemporaryDirectory() as mirror:
            with open(os.path.join(mirror, self.fn), "w") as f:
                f.write("bad")
            with HttpServerMock(mirror) as srv:
                scm = self.createUrlScm(
                    { "digestSHA256" : self.urlSha256 },
                    preMirrors = [{
                        "scm" : "url",
                        "url" : r".*/(.*)",
                        "mirror" : r"http://127.0.0.1:{}/\1".format(srv.port),
                    }]
                )
                with TemporaryWorkspace() as workspace:
                    self.invokeScm(workspace, scm)
                    self.assertContent(os.path.join(workspace, self.fn))

                self.assertEqual(1, srv.getRequests)

    def testBrokenPrimaryFallback(self):
        """A broken file on the primary URL is skipped for fallback mirrors"""
        with tempfile.TemporaryDirectory() as tmp:
            rogueFile = os.path.join(tmp, self.fn)
            with open(rogueFile, "w") as f:
                f.write("bad")
            mirror = os.path.join(tmp, "mirror")
            os.makedirs(mirror)
            shutil.copy(self.path, os.path.join(mirror, self.fn))

            scm = self.createUrlScm(
                { "url" : makeFileUrl(rogueFile),
                  "digestSHA512" : self.urlSha512 },
                fallbackMirrors=[ { 'scm' : 'url',
                                    'url' : r".*/(.*)",
                                    'mirror' : escapeMirrorFileName(mirror) + r"/\1",
                                  }
                                ])

            with TemporaryWorkspace() as workspace:
                self.invokeScm(workspace, scm)
                self.assertContent(os.path.join(workspace, self.fn))

    def testBrokenNotKept(self):
        """A file that does not match the digest is not kept in the workspace"""
        scm = self.createUrlScm({ "digestSHA1" : "0"*40 })
        with TemporaryWorkspace() as workspace:
            with self.assertRaises(InvocationError):
                self.invokeScm(workspace, scm)
            self.assertNotExists(os.path.join(workspace, self.fn))

            # A second attempt with the right digest succeeds
            scm = self.createUrlScm({ "digestSHA1" : self.urlSha1 })
            self.invokeScm(workspace, scm)
            self.assertContent(os.path.join(workspace, self.fn))

    def testBrokenNotUploaded(self):
        """Broken files from a mirror are not uploaded to other mirrors"""
        with tempfile.TemporaryDirectory() as m:
            rogueMirror = os.path.join(m, "rogue")
            os.makedirs(rogueMirror)
            with open(os.path.join(rogueMirror, self.fn), "w") as f:
                f.write("bad")
            uploadMirror = os.path.join(m, "upload")
            uploadMirrorPath = os.path.join(uploadMirror, self.fn)

            scm = self.createUrlScm(
                { "url" : makeFileUrl(os.path.join(INVALID_FILE, self.fn)),
                  "digestSHA1" : self.urlSha1 },
                preMirrors=[{
                    'scm' : 'url',
                    'url' : r".*/(.*)",
                    'mirror' : escapeMirrorFileName(rogueMirror) + r"/\1",
                }],
                fallbackMirrors=[{
                    'scm' : 'url',
                    'url' : r".*/(.*)",
                    'mirror' : escapeMirrorFileName(uploadMirror) + r"/\1",
                    'upload' : True,
                }],
            )

            with TemporaryWorkspace() as workspace:
                with self.assertRaises(InvocationError):
                    self.invokeScm(workspace, scm)

            self.assertNotExists(uploadMirrorPath)

    def testNoUploadBroken(self):
        """Broken artifacts are not uploaded"""
        with tempfile.TemporaryDirectory() as mirror:
            mirrorPath = os.path.join(mirror, self.fn)
            scm = self.createUrlScm(
                { "digestSHA1" : "0"*40 },
                preMirrors=[ { 'scm' : 'url',
                               'url' : r".*/(.*)",
                               'mirror' : escapeMirrorFileName(mirror) + r"/\1",
                               'upload' : True
                             }
                           ])

            with TemporaryWorkspace() as workspace:
                with self.assertRaises(InvocationError):
                    self.invokeScm(workspace, scm)

            self.assertNotExists(mirrorPath)


class TestContentAddressableMirrors(UrlScmTest, TestCase):

    def assertExists(self, fn):
        self.assertTrue(os.path.exists(fn), "file "+fn+" does not exist")

    def assertNotExists(self, fn):
        self.assertFalse(os.path.exists(fn), "file "+fn+" does exist")

    @staticmethod
    def casPath(algo, digest):
        return "/".join([algo, digest[0:2], digest[2:4], digest[4:]])

    @staticmethod
    def casMirror(mirror, **kwargs):
        ret = {
            'scm' : 'url',
            'url' : r".+",
            'mirror' : mirror,
            'contentAddressable' : True,
        }
        ret.update(kwargs)
        return ret

    def getMirrorUrls(self, scm):
        props = scm.getProperties(False)
        return props['preMirrors'], props['fallbackMirrors']

    def testDigestSelection(self):
        """The strongest available digest is used"""
        mirrors = [ self.casMirror("/mirror") ]

        scm = self.createUrlScm({ "digestSHA1" : self.urlSha1 },
                                preMirrors=mirrors, fallbackMirrors=mirrors)
        self.assertEqual(self.getMirrorUrls(scm),
            ([ "/mirror/" + self.casPath("sha1", self.urlSha1) ],
             [ "/mirror/" + self.casPath("sha1", self.urlSha1) ]))

        scm = self.createUrlScm({ "digestSHA1" : self.urlSha1,
                                  "digestSHA256" : self.urlSha256 },
                                preMirrors=mirrors)
        self.assertEqual(self.getMirrorUrls(scm),
            ([ "/mirror/" + self.casPath("sha256", self.urlSha256) ], []))

        scm = self.createUrlScm({ "digestSHA1" : self.urlSha1,
                                  "digestSHA256" : self.urlSha256,
                                  "digestSHA512" : self.urlSha512 },
                                preMirrors=mirrors)
        self.assertEqual(self.getMirrorUrls(scm),
            ([ "/mirror/" + self.casPath("sha512", self.urlSha512) ], []))

    def testUrlIndependent(self):
        """The mirror location does not depend on the URL"""
        mirrors = [ self.casMirror("https://mirror.test/cas/") ]
        expected = "https://mirror.test/cas/" + self.casPath("sha256", self.urlSha256)

        scm1 = self.createUrlScm({ "url" : "https://upstream.test/foo-1.0.tar.gz",
                                   "digestSHA256" : self.urlSha256 },
                                 preMirrors=mirrors)
        scm2 = self.createUrlScm({ "url" : "https://proxy.test/x/y/bar.tgz",
                                   "digestSHA256" : self.urlSha256 },
                                 preMirrors=mirrors)
        self.assertEqual(self.getMirrorUrls(scm1), ([expected], []))
        self.assertEqual(self.getMirrorUrls(scm2), ([expected], []))

    def testUrlFilter(self):
        """The url regex selects the files that are mirrored"""
        mirrors = [ self.casMirror("/mirror", url=r"https?://") ]

        scm = self.createUrlScm({ "url" : "https://upstream.test/foo.tgz",
                                  "digestSHA1" : self.urlSha1 },
                                preMirrors=mirrors)
        self.assertEqual(self.getMirrorUrls(scm),
            ([ "/mirror/" + self.casPath("sha1", self.urlSha1) ], []))

        scm = self.createUrlScm({ "url" : "file:///tmp/foo.tgz",
                                  "digestSHA1" : self.urlSha1 },
                                preMirrors=mirrors)
        self.assertEqual(self.getMirrorUrls(scm), ([], []))

    def testBackReferences(self):
        """Back references to the url regex are substituted in the mirror"""
        mirrors = [ self.casMirror(r"/mirror/\1", url=r"https?://([^/]+)/") ]
        scm = self.createUrlScm({ "url" : "https://upstream.test/foo/bar.tgz",
                                  "digestSHA1" : self.urlSha1 },
                                preMirrors=mirrors)
        self.assertEqual(self.getMirrorUrls(scm),
            ([ "/mirror/upstream.test/" + self.casPath("sha1", self.urlSha1) ], []))

    def testNoMirrorsIfIndeterministic(self):
        """Content addressable mirrors require a digest"""
        scm = self.createUrlScm(preMirrors=[ self.casMirror("/mirror") ])
        self.assertEqual(self.getMirrorUrls(scm), ([], []))

    def testMixed(self):
        """Content addressable and regular mirrors can be mixed"""
        scm = self.createUrlScm(
            { "url" : "https://upstream.test/foo.tgz",
              "digestSHA1" : self.urlSha1 },
            preMirrors=[
                self.casMirror("/cas"),
                { 'scm' : 'url', 'url' : r".*/(.*)", 'mirror' : r"/plain/\1" },
            ])
        self.assertEqual(self.getMirrorUrls(scm),
            ([ "/cas/" + self.casPath("sha1", self.urlSha1), "/plain/foo.tgz" ], []))

    def testFileMirrorUploadAndUse(self):
        """A local content addressable mirror is filled and used"""
        with tempfile.TemporaryDirectory() as mirror:
            mirrorPath = os.path.join(mirror, *self.casPath("sha256", self.urlSha256).split("/"))
            mirrors = [ self.casMirror(escapeMirrorFileName(mirror), upload=True) ]

            # Download from primary URL and fill mirror
            scm = self.createUrlScm({ "digestSHA256" : self.urlSha256 },
                                    preMirrors=mirrors)
            with TemporaryWorkspace() as workspace:
                self.invokeScm(workspace, scm)
                self.assertContent(os.path.join(workspace, self.fn))
            self.assertExists(mirrorPath)
            self.assertContent(mirrorPath)

            # Primary URL is unavailable and has another name. The file must
            # still be found in the mirror.
            scm = self.createUrlScm(
                { "url" : makeFileUrl(os.path.join(INVALID_FILE, "other.txt")),
                  "digestSHA256" : self.urlSha256 },
                preMirrors=mirrors)
            with TemporaryWorkspace() as workspace:
                self.invokeScm(workspace, scm)
                self.assertContent(os.path.join(workspace, "other.txt"))

    def testHttpMirrorUploadAndUse(self):
        """A HTTP content addressable mirror is filled and used"""
        with tempfile.TemporaryDirectory() as mirror:
            mirrorPath = os.path.join(mirror, "cas",
                                      *self.casPath("sha1", self.urlSha1).split("/"))
            with HttpServerMock(mirror) as srv:
                mirrors = [ self.casMirror("http://127.0.0.1:{}/cas".format(srv.port),
                                           upload=True) ]
                scm = self.createUrlScm({ "digestSHA1" : self.urlSha1 },
                                        fallbackMirrors=mirrors)
                with TemporaryWorkspace() as workspace:
                    self.invokeScm(workspace, scm)
                self.assertEqual(1, srv.putRequests)
                self.assertExists(mirrorPath)
                self.assertContent(mirrorPath)

                scm = self.createUrlScm(
                    { "url" : makeFileUrl(os.path.join(INVALID_FILE, self.fn)),
                      "digestSHA1" : self.urlSha1 },
                    fallbackMirrors=mirrors)
                with TemporaryWorkspace() as workspace:
                    self.invokeScm(workspace, scm)
                    self.assertContent(os.path.join(workspace, self.fn))
                self.assertEqual(1, srv.getRequests)
                self.assertEqual(1, srv.putRequests)

    def testCorruptEntryFallback(self):
        """A corrupt entry in a content addressable mirror is skipped"""
        with tempfile.TemporaryDirectory() as mirror:
            mirrorPath = os.path.join(mirror, *self.casPath("sha256", self.urlSha256).split("/"))
            os.makedirs(os.path.dirname(mirrorPath))
            with open(mirrorPath, "w") as f:
                f.write("bad")

            scm = self.createUrlScm({ "digestSHA256" : self.urlSha256 },
                                    preMirrors=[ self.casMirror(escapeMirrorFileName(mirror)) ])
            with TemporaryWorkspace() as workspace:
                self.invokeScm(workspace, scm)
                self.assertContent(os.path.join(workspace, self.fn))


@skipIf(isWindows(), "requires UNIX platform")
class TestFileMode(UrlScmTest, TestCase):

    def testOldDefaultFileMode(self):
        """Test old behaviour of defaultFileMode policy"""
        os.chmod(self.path, 0o764)
        with TemporaryWorkspace() as workspace:
            self.invokeScm(workspace, self.createUrlScm())
            self.assertMode(os.path.join(workspace, self.fn), 0o764)

    def testNewDefaultFileMode(self):
        """Test new behaviour of defaultFileMode policy"""
        os.chmod(self.path, 0o764)
        with TemporaryWorkspace() as workspace:
            self.invokeScm(workspace, self.createUrlScm(defaultFileMode=True))
            self.assertMode(os.path.join(workspace, self.fn), 0o600)

    def testFileModeOverride(self):
        """Test that fileMode attribute takes precedence"""
        os.chmod(self.path, 0o777)
        with TemporaryWorkspace() as workspace:
            scm = self.createUrlScm({ "fileMode" : 0o640 },
                                    defaultFileMode=True)
            self.invokeScm(workspace, scm)
            self.assertMode(os.path.join(workspace, self.fn), 0o640)

    def testSwitch(self):
        os.chmod(self.path, 0o777)
        with TemporaryWorkspace() as workspace:
            oldScm = self.createUrlScm({ "fileMode" : 0o640 }, defaultFileMode=True)

            self.invokeScm(workspace, oldScm)
            self.assertMode(os.path.join(workspace, self.fn), 0o640)

            newScm = self.createUrlScm({ "fileMode" : 0o444 })

            self.assertTrue(newScm.canSwitch(oldScm))
            self.invokeScm(workspace, newScm, switch=True, oldScm=oldScm)
            self.assertMode(os.path.join(workspace, self.fn), 0o444)


class TestFileModeParsing(TestCase):
    def testParseInvalid(self):
        with self.assertRaises(ValueError):
            parseMode({})
        with self.assertRaises(ValueError):
            parseMode(None)

        with self.assertRaises(ValueError):
            parseMode("r+x")
        with self.assertRaises(KeyError):
            parseMode("f=rw")
        with self.assertRaises(ValueError):
            parseMode("u,g")
        with self.assertRaises(ValueError):
            parseMode("g=rw,")
        with self.assertRaises(ValueError):
            parseMode("u=rw=x")

    def testParse(self):
        self.assertEqual(parseMode(42), 42)

        self.assertEqual(parseMode("u="), 0)
        self.assertEqual(parseMode("u=rw"), 0o600)
        self.assertEqual(parseMode("u=rw,u=r"), 0o400)
        self.assertEqual(parseMode("u=rwx,g=rx,o=rx"), 0o755)

    def testDump(self):
        self.assertEqual(dumpMode(None), None)
        self.assertEqual(dumpMode(0), "")
        self.assertEqual(dumpMode(0o600), "u=rw")
        self.assertEqual(dumpMode(0o400), "u=r")
        self.assertEqual(dumpMode(0o755), "u=rwx,g=rx,o=rx")


class TestExtraction(UrlScmExecutor, TestCase):

    def assertFileMd5(self, fn, digest):
        with open(fn, "rb") as f:
            d = hashlib.md5()
            d.update(f.read())
        self.assertEqual(digest, asHexStr(d.digest()))

    def assertTree(self, workspace, prefix="foo-1.2.3"):
        self.assertFileMd5(os.path.join(workspace, prefix, "configure"),
                           "394cded5228db39cb4d040e866134252")
        self.assertFileMd5(os.path.join(workspace, prefix, "src/main.c"),
                           "0790c8c6a3871d0c3bed428b4ae240c4")

    def testArchive(self):
        for ext in ("tar", "tar.bz2", "tar.gz", "tar.xz", "zip"):
            with self.subTest(extension=ext):
                self.url = makeFileUrl(os.path.abspath("data/url-scm/foo-1.2.3." + ext))
                with TemporaryWorkspace() as workspace:
                    scm = self.createUrlScm()
                    self.invokeScm(workspace, scm)
                    self.assertTree(workspace)

    def testStripComponents(self):
        self.url = makeFileUrl(os.path.abspath("data/url-scm/foo-1.2.3.tar"))
        with TemporaryWorkspace() as workspace:
            scm = self.createUrlScm({ "stripComponents" : 1 })
            self.invokeScm(workspace, scm)
            self.assertTree(workspace, "")

    def testStripComponentsUnsupported(self):
        self.url = makeFileUrl(os.path.abspath("data/url-scm/foo-1.2.3.zip"))
        with TemporaryWorkspace() as workspace:
            scm = self.createUrlScm({ "stripComponents" : 1 })
            with self.assertRaises(BuildError):
                self.invokeScm(workspace, scm)

    @skipIf(isWindows(), "requires UNIX platform")
    def testSingleFile(self):
        for ext in ("gz", "xz"):
            with self.subTest(extension=ext):
                self.url = makeFileUrl(os.path.abspath("data/url-scm/test.txt." + ext))
                with TemporaryWorkspace() as workspace:
                    scm = self.createUrlScm()
                    self.invokeScm(workspace, scm)
                    self.assertTrue(os.path.exists(os.path.join(workspace, "..",
                                                                "download", "test.txt." + ext)))
                    self.assertFileMd5(os.path.join(workspace, "test.txt"),
                                       "d3b07384d113edec49eaa6238ad5ff00")

    def testNoSeparate(self):
        self.url = makeFileUrl(os.path.abspath("data/url-scm/foo-1.2.3.zip"))
        with TemporaryWorkspace() as workspace:
            scm = self.createUrlScm(separateDownload=False)
            self.invokeScm(workspace, scm)
            self.assertTrue(os.path.exists(os.path.join(workspace, "foo-1.2.3.zip")))
            self.assertTree(workspace)

    def testNoExtrace(self):
        self.url = makeFileUrl(os.path.abspath("data/url-scm/foo-1.2.3.tar"))
        for extract in ("no", False):
            with self.subTest(mode=extract):
                with TemporaryWorkspace() as workspace:
                    scm = self.createUrlScm({ "extract" : extract })
                    self.invokeScm(workspace, scm)
                    self.assertTrue(os.path.exists(os.path.join(workspace, "foo-1.2.3.tar")))
                    self.assertFalse(os.path.isdir(os.path.join(workspace, "foo-1.2.3")))

    def testSpecificExtract(self):
        self.url = makeFileUrl(os.path.abspath("data/url-scm/foo-1.2.3.tar"))
        with TemporaryWorkspace() as workspace:
            scm = self.createUrlScm({ "extract" : "tar" })
            self.invokeScm(workspace, scm)
            self.assertTree(workspace)

    def testWrongSpecificExtract(self):
        self.url = makeFileUrl(os.path.abspath("data/url-scm/foo-1.2.3.tar"))
        with TemporaryWorkspace() as workspace:
            scm = self.createUrlScm({ "extract" : "zip" })
            with self.assertRaises(InvocationError):
                self.invokeScm(workspace, scm)

    def testWorkspaceDeleted(self):
        """After the workspace was deleted, the archive is extracted again."""
        self.url = makeFileUrl(os.path.abspath("data/url-scm/foo-1.2.3.tar"))
        with TemporaryWorkspace() as workspace:
            scm = self.createUrlScm()
            self.invokeScm(workspace, scm)
            self.assertTree(workspace)

            shutil.rmtree(workspace)
            os.mkdir(workspace)
            self.invokeScm(workspace, scm, workspaceCreated=True)
            self.assertTree(workspace)

    def testScmDirDeleted(self):
        """After the subdirectory in the workspace was deleted, the archive is extracted again"""
        self.url = makeFileUrl(os.path.abspath("data/url-scm/foo-1.2.3.tar"))
        with TemporaryWorkspace() as workspace:
            scm = self.createUrlScm({ "dir" : "subdir" })
            subdir = os.path.join(workspace, "subdir")

            self.invokeScm(workspace, scm)
            self.assertTree(subdir)

            shutil.rmtree(subdir)
            self.invokeScm(workspace, scm)
            self.assertTree(subdir)
