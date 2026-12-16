# Bob build tool
# SPDX-License-Identifier: GPL-3.0-or-later

"""Regression coverage for managed, recipe-local SCM patch overlays."""

from unittest import TestCase, skipUnless
from unittest.mock import patch
import asyncio
import base64
import io
import os
import schema
import shutil
import subprocess
import tempfile
from types import SimpleNamespace

from bob.errors import BuildError, ParseError
from bob.scm.git import GitScm
from bob.input.cache import InputFiles
from bob.scm.patch import _Patch, _PatchState, getPatchFingerprint, getPatchStatus, \
    overlayFingerprint, removePatches, resolvePatches
from bob.scm.scm import Scm, ScmAudit, ScmStatus, ScmTaint, nestedScmPaths
from bob.stringparser import Env
from bob.utils import canSymlink, hashDirectory, isWindows


def resolve(recipe, patches):
    """Resolve recipe patches like Bob does unless they are persisted already."""
    if patches is None or any('__data' in p for p in patches):
        return patches
    return resolvePatches(recipe, patches, InputFiles(None))


class DummyScm(Scm):
    def __init__(self, recipe, patches=None, directory='src'):
        spec = {'recipe': recipe, 'dir': directory, '__source': 'dummy source'}
        patches = resolve(recipe, patches)
        if patches is not None:
            spec['patches'] = patches
        super().__init__(spec, [])
        self.directory = directory

    def getDirectory(self): return self.directory
    async def _invoke(self, invoker, workspaceCreated): pass
    async def _switch(self, invoker, oldScm): return True
    def _canSwitch(self, oldScm): return isinstance(oldScm, DummyScm)
    def getProperties(self, isJenkins, pretty=False):
        ret = super().getProperties(isJenkins, pretty)
        ret.update({'scm': 'dummy', 'dir': self.directory})
        return ret
    def _asDigestScript(self): return 'dummy'
    def isDeterministic(self): return True

    def _status(self, workspace):
        """Compare with the pristine copy of the sources, if there is one.

        Like a real SCM, the SCM directory is compared as a whole.
        """
        pristine = pristinePath(workspace, self.directory)
        if os.path.isdir(pristine) and (hashDirectory(pristine) ==
                hashDirectory(os.path.join(workspace, self.directory))):
            return ScmStatus()
        return ScmStatus(ScmTaint.modified)


class DummyAudit(ScmAudit):
    """Audit of a DummyScm. Compares with the pristine copy like DummyScm."""
    meta = False

    async def _scanDir(self, workspace, dir, extra):
        pass

    async def _scanModified(self, workspace, dir):
        pristine = pristinePath(workspace, dir)
        files = not (os.path.isdir(pristine) and (hashDirectory(pristine) ==
                     hashDirectory(os.path.join(workspace, dir))))
        return (files, self.meta)

    def _load(self, data):
        pass

    def dump(self):
        return {'modified': self._modified}


def pristinePath(workspace, directory):
    """Location of the pristine sources of a DummyScm, i.e. its "repository"."""
    return os.path.join(workspace, os.pardir, 'pristine', directory)


class UpdatingScm(DummyScm):
    """Simulates an SCM that updates an existing checkout."""
    def __init__(self, recipe, workspace, update, patches):
        super().__init__(recipe, patches)
        self.workspace = workspace
        self.update = update
        self.seen = None

    async def _invoke(self, invoker, workspaceCreated):
        if self.update is None:
            return
        await self._prepareUpdate(invoker)
        path = os.path.join(self.workspace, 'src', 'message')
        with open(path) as f:
            self.seen = f.read()
        with open(path, 'w', newline='') as f:
            f.write(self.update)
        pristine = pristinePath(self.workspace, 'src')
        if os.path.isdir(pristine):
            with open(os.path.join(pristine, 'message'), 'w', newline='') as f:
                f.write(self.update)


class RecreatingScm(DummyScm):
    """Simulates a fresh checkout of a missing directory."""
    async def _invoke(self, invoker, workspaceCreated):
        os.makedirs(invoker.joinPath('src'), exist_ok=True)
        with open(invoker.joinPath('src', 'message'), 'w', newline='') as f:
            f.write('old\n')


class PluginScm(DummyScm):
    def _hasJenkinsPlugin(self): return True
    def asJenkins(self, workPath, config): return 'plugin'


class Invoker:
    def __init__(self, workspace):
        self.workspace = workspace
        self.infoMessages = []
        self.commands = []

    def joinPath(self, *parts): return os.path.join(self.workspace, *parts)

    def info(self, *args): self.infoMessages.append(' '.join(map(str, args)))

    def fail(self, *args):
        raise BuildError(' '.join(map(str, args)))

    async def runCommand(self, args, cwd=None, stdout=None, stderr=None,
                         env=None, specEnv=True):
        self.commands.append(args)
        ret = subprocess.run(args, cwd=self.joinPath(cwd) if cwd else self.workspace,
                             env={**os.environ, **(env or {})}, text=True,
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE)
        return SimpleNamespace(returncode=ret.returncode, stdout=ret.stdout,
                               stderr=ret.stderr)


class TestScmPatches(TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.recipe = os.path.join(self.temp.name, 'recipe.yaml')
        self.workspace = os.path.join(self.temp.name, 'workspace')
        os.makedirs(os.path.join(self.workspace, 'src'))
        with open(os.path.join(self.workspace, 'src', 'message'), 'w', newline='') as f:
            f.write('old\n')
        self.snapshot()

    def tearDown(self):
        self.temp.cleanup()

    def snapshot(self, directory='src'):
        """Take the current sources as pristine sources of the DummyScm."""
        pristine = pristinePath(self.workspace, directory)
        shutil.rmtree(pristine, ignore_errors=True)
        shutil.copytree(os.path.join(self.workspace, directory), pristine, symlinks=True)

    def writeFile(self, name, content):
        path = os.path.join(self.workspace, 'src', name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', newline='') as f:
            f.write(content)

    def treeDigest(self):
        return hashDirectory(os.path.join(self.workspace, 'src'), ignoreDirs=[])

    def writePatch(self, body):
        with open(os.path.join(self.temp.name, 'change.patch'), 'w', newline='') as f:
            f.write(body)

    def scm(self, patches):
        return DummyScm(self.recipe, patches)

    def unapply(self, scm, invoker):
        """Remove the applied patches like an SCM update does."""
        asyncio.run(removePatches(invoker, scm.getDirectory()))

    def markApplied(self, scm):
        """Record the patches of scm as applied without touching the files."""
        _PatchState(self.workspace).set(scm.getDirectory(), {
            'patches': scm.getProperties(False)['patches'],
            'fingerprint': overlayFingerprint(self.workspace, 'src', [], [])})

    def patchStatus(self):
        return getPatchStatus(self.workspace, 'src')

    def testChangedPatchReversesPersistedOldContents(self):
        """A changed patch file is reversed with the recorded old content, not with the new file"""
        self.writePatch('--- a/message\n+++ b/message\n@@ -1 +1 @@\n-old\n+first\n')
        old = self.scm([{'file': 'change.patch'}])
        invoker = Invoker(self.workspace)
        asyncio.run(old.invoke(invoker, False))
        properties = old.getProperties(False)

        self.writePatch('--- a/message\n+++ b/message\n@@ -1 +1 @@\n-old\n+second\n')
        new = self.scm([{'file': 'change.patch'}])
        asyncio.run(new.switch(invoker, self.scm(properties['patches'])))
        with open(os.path.join(self.workspace, 'src', 'message')) as f:
            self.assertEqual(f.read(), 'old\n')
        asyncio.run(new.invoke(invoker, False))

        with open(os.path.join(self.workspace, 'src', 'message')) as f:
            self.assertEqual(f.read(), 'second\n')

    def testFailedPatchesAreNotReversedBeforeApplyingFix(self):
        """Patches that failed to apply are not reversed when switching to the corrected ones"""
        self.writePatch('--- a/missing\n+++ b/missing\n@@ -1 +1 @@\n-old\n+bad\n')
        failed = self.scm([{'file': 'change.patch'}])
        invoker = Invoker(self.workspace)
        with self.assertRaises(BuildError):
            asyncio.run(failed.invoke(invoker, False))
        self.assertIsNone(self.patchStatus())
        self.writePatch('--- a/message\n+++ b/message\n@@ -1 +1 @@\n-old\n+fixed\n')
        new = self.scm([{'file': 'change.patch'}])

        asyncio.run(new.switch(invoker, failed))
        asyncio.run(new.invoke(invoker, False))

        with open(os.path.join(self.workspace, 'src', 'message')) as f:
            self.assertEqual(f.read(), 'fixed\n')

    def testFailureInLaterFileLeavesCompleteTreeUnchanged(self):
        """A patch that fails in a later file does not modify the earlier files either"""
        self.writePatch('--- a/message\n+++ b/message\n@@ -1 +1 @@\n-old\n+new\n'
                        '--- a/missing\n+++ b/missing\n@@ -1 +1 @@\n-old\n+new\n')
        before = self.treeDigest()
        with self.assertRaises(BuildError):
            asyncio.run(self.scm([{'file': 'change.patch'}]).invoke(
                Invoker(self.workspace), False))
        self.assertEqual(self.treeDigest(), before)
        self.assertIsNone(self.patchStatus())

    def testFailureInLaterPatchLeavesCompleteStackUnchanged(self):
        """If a later patch fails, the already applied patches of the stack are rolled back"""
        self.writePatch('--- a/message\n+++ b/message\n@@ -1 +1 @@\n-old\n+new\n')
        with open(os.path.join(self.temp.name, 'bad.patch'), 'w', newline='') as f:
            f.write('--- a/message\n+++ b/message\n@@ -1 +1 @@\n-wrong\n+bad\n')
        before = self.treeDigest()
        with self.assertRaises(BuildError):
            asyncio.run(self.scm([{'file': 'change.patch'}, {'file': 'bad.patch'}]).invoke(
                Invoker(self.workspace), False))
        self.assertEqual(self.treeDigest(), before)
        self.assertIsNone(self.patchStatus())

    def testFailedStackRestoresModifiedAndCreatedFiles(self):
        """Rolling back a failed stack restores modified files and removes created ones"""
        self.writePatch('--- a/message\n+++ b/message\n@@ -1 +1 @@\n-old\n+new\n'
                        '--- /dev/null\n+++ b/added\n@@ -0,0 +1 @@\n+added\n')
        with open(os.path.join(self.temp.name, 'bad.patch'), 'w', newline='') as f:
            f.write('--- a/added\n+++ b/added\n@@ -1 +1 @@\n-wrong\n+bad\n')
        if not isWindows():
            os.chmod(os.path.join(self.workspace, 'src', 'message'), 0o755)
        before = self.treeDigest()
        with self.assertRaises(BuildError) as error:
            asyncio.run(self.scm([{'file': 'change.patch'}, {'file': 'bad.patch'}]).invoke(
                Invoker(self.workspace), False))
        self.assertIn('Hunk #1 FAILED', error.exception.help)
        self.assertEqual(self.treeDigest(), before)
        if not isWindows(): # no executable bit
            self.assertEqual(os.stat(os.path.join(self.workspace, 'src', 'message')).st_mode & 0o777,
                             0o755)
        self.assertEqual(sorted(os.listdir(os.path.join(self.workspace, 'src'))), ['message'])

    def testFailedRollbackLeavesUnknownState(self):
        """A rollback that fails leaves an unknown state that only a fresh checkout resolves"""
        self.writePatch('--- a/message\n+++ b/message\n@@ -1 +1 @@\n-old\n+new\n')
        with open(os.path.join(self.temp.name, 'bad.patch'), 'w', newline='') as f:
            f.write('--- a/message\n+++ b/message\n@@ -1 +1 @@\n-wrong\n+bad\n')
        run = _Patch.run
        async def failReverse(self, invoker, directory, reverse=False):
            if reverse:
                raise BuildError('simulated failure')
            await run(self, invoker, directory, reverse)
        scm = self.scm([{'file': 'change.patch'}, {'file': 'bad.patch'}])
        invoker = Invoker(self.workspace)
        with patch.object(_Patch, 'run', failReverse):
            with self.assertRaises(BuildError):
                asyncio.run(scm.invoke(invoker, False))
        self.assertEqual(self.patchStatus(), 'unknown')
        self.assertTrue(scm.status(self.workspace).error)

        # Neither applying nor removing the patches is possible anymore.
        with self.assertRaisesRegex(BuildError, 'Unknown state'):
            asyncio.run(scm.invoke(invoker, False))
        with self.assertRaisesRegex(BuildError, 'Unknown state'):
            asyncio.run(scm.switch(invoker, scm))

        # A fresh checkout starts over.
        shutil.rmtree(os.path.join(self.workspace, 'src'))
        asyncio.run(RecreatingScm(self.recipe, [{'file': 'change.patch'}]).invoke(
            invoker, True))
        self.assertEqual(self.patchStatus(), 'applied')
        with open(os.path.join(self.workspace, 'src', 'message')) as f:
            self.assertEqual(f.read(), 'new\n')

    @skipUnless(not isWindows() and os.geteuid() != 0,
                "Requires a read-only directory")
    def testFailureAfterDryRunLeavesUnknownState(self):
        """A patch that fails after its dry-run leaves a partially patched, unknown state"""
        sub = os.path.join(self.workspace, 'src', 'sub')
        os.makedirs(sub)
        with open(os.path.join(sub, 'file'), 'w', newline='') as f:
            f.write('old\n')
        self.writePatch('--- a/message\n+++ b/message\n@@ -1 +1 @@\n-old\n+new\n'
                        '--- a/sub/file\n+++ b/sub/file\n@@ -1 +1 @@\n-old\n+new\n')
        scm = self.scm([{'file': 'change.patch'}])
        os.chmod(sub, 0o555)
        try:
            with self.assertRaisesRegex(BuildError, 'after successful dry-run'):
                asyncio.run(scm.invoke(Invoker(self.workspace), False))
        finally:
            os.chmod(sub, 0o755)
        self.assertEqual(self.patchStatus(), 'unknown')
        with open(os.path.join(self.workspace, 'src', 'message')) as f:
            self.assertEqual(f.read(), 'new\n')
        with open(os.path.join(sub, 'file')) as f:
            self.assertEqual(f.read(), 'old\n')

    def testCreationAndReverseCreationRefuseExistingTarget(self):
        """Creating a file, or reversing its deletion, refuses to overwrite an existing file"""
        for body, reverse in (
                ('--- /dev/null\n+++ b/message\n@@ -0,0 +1 @@\n+new\n', False),
                ('--- a/message\n+++ /dev/null\n@@ -1 +0,0 @@\n-old\n', True)):
            self.writePatch(body)
            scm = self.scm([{'file': 'change.patch'}])
            with self.assertRaisesRegex(BuildError, 'already exists'):
                if reverse:
                    self.markApplied(scm)
                    self.unapply(scm, Invoker(self.workspace))
                else:
                    asyncio.run(scm.invoke(Invoker(self.workspace), False))
            with open(os.path.join(self.workspace, 'src', 'message')) as f:
                self.assertEqual(f.read(), 'old\n')

    def testResolvedFilesAreTracked(self):
        """Patch files, series files and globs are tracked as recipe inputs"""
        def inputFiles():
            ret = InputFiles(None)
            ret.calcPreValidationDigest(Env(), False)
            return ret

        def write(name, content):
            with open(os.path.join(self.temp.name, name), 'w', newline='') as f:
                f.write(content)

        # The patches are resolved after the cache validation, like when
        # calculating the packages.
        self.writePatch('--- a/message\n+++ b/message\n@@ -1 +1 @@\n-old\n+new\n')
        write('series', 'change.patch\n')
        inputs = inputFiles()
        resolvePatches(self.recipe, [{'series': 'series'}, {'files': '*.patch'}], inputs)
        cache = io.BytesIO()
        inputs.writeCacheHeader(cache)

        def isUnchanged():
            cache.seek(0)
            checker = inputFiles()
            if not checker.validateCache(cache):
                return False
            # A validated cache yields the same key as the calculated one
            self.assertEqual(checker.calcPostValidationDigest(),
                             inputs.calcPostValidationDigest())
            return True

        self.assertTrue(isUnchanged())

        # New and removed glob matches
        write('other.patch', '')
        self.assertFalse(isUnchanged())
        os.unlink(os.path.join(self.temp.name, 'other.patch'))
        self.assertTrue(isUnchanged())

        # Changed series file
        write('series', '# changed\nchange.patch\n')
        self.assertFalse(isUnchanged())
        write('series', 'change.patch\n')
        self.assertTrue(isUnchanged())

        # Changed patch file
        self.writePatch('--- a/message\n+++ b/message\n@@ -1 +1 @@\n-old\n+other\n')
        self.assertFalse(isUnchanged())

    def testUnresolvedPatchesAreRejected(self):
        """SCMs refuse patch entries that were not resolved by the recipe parser"""
        self.writePatch('--- a/message\n+++ b/message\n@@ -1 +1 @@\n-old\n+new\n')
        spec = {'scm': 'git', 'url': 'https://example.invalid/repo.git',
                'recipe': self.recipe, '__source': 'test', 'dir': 'src',
                'patches': [{'file': 'change.patch'}]}
        with self.assertRaisesRegex(ParseError, 'Unresolved patch'):
            GitScm(spec)

    def testSeriesAppliesInOrderAndRejectsOptions(self):
        """A series applies its patches in order and rejects options after the file name"""
        for name, before, after in (('first.patch', 'old', 'first'),
                                    ('second.patch', 'first', 'second')):
            with open(os.path.join(self.temp.name, name), 'w', newline='') as f:
                f.write('--- a/message\n+++ b/message\n@@ -1 +1 @@\n-{}\n+{}\n'
                        .format(before, after))
        with open(os.path.join(self.temp.name, 'series'), 'w', newline='') as f:
            f.write('# vendor fixes\n\nfirst.patch\nsecond.patch\n')
        asyncio.run(self.scm([{'series': 'series'}]).invoke(Invoker(self.workspace), False))
        with open(os.path.join(self.workspace, 'src', 'message')) as f:
            self.assertEqual(f.read(), 'second\n')

        with open(os.path.join(self.temp.name, 'series'), 'w', newline='') as f:
            f.write('first.patch -p1\n')
        with self.assertRaises(ParseError):
            self.scm([{'series': 'series'}])

    def testFilesGlobAppliesSortedMatchesAndRejectsEmptyPatterns(self):
        """A 'files' glob applies its matches sorted and rejects empty or recursive globs"""
        os.makedirs(os.path.join(self.temp.name, 'patches'))
        for name, before, after in (('foo-20.patch', 'first', 'second'),
                                    ('foo-10.patch', 'old', 'first')):
            with open(os.path.join(self.temp.name, 'patches', name), 'w', newline='') as f:
                f.write('--- a/message\n+++ b/message\n@@ -1 +1 @@\n-{}\n+{}\n'
                        .format(before, after))

        scm = self.scm([{'files': 'patches/foo*.patch'}])
        asyncio.run(scm.invoke(Invoker(self.workspace), False))
        with open(os.path.join(self.workspace, 'src', 'message')) as f:
            self.assertEqual(f.read(), 'second\n')
        self.assertEqual([patch['file'] for patch in scm.getProperties(False)['patches']],
                         [os.path.join('patches', 'foo-10.patch'),
                          os.path.join('patches', 'foo-20.patch')])

        for pattern in ('patches/missing*.patch', '**/*.patch'):
            with self.assertRaises(ParseError):
                self.scm([{'files': pattern}])

    def testPathsOutsideOfRecipeDirectory(self):
        """Patches may be outside of the recipe directory, given as absolute or relative path"""
        outside = tempfile.mkdtemp(dir=self.temp.name)
        with open(os.path.join(outside, 'fix.patch'), 'w', newline='') as f:
            f.write('--- a/message\n+++ b/message\n@@ -1 +1 @@\n-old\n+new\n')
        with open(os.path.join(outside, 'series'), 'w', newline='') as f:
            f.write('fix.patch\n')
        recipeDir = os.path.join(self.temp.name, 'recipes')
        os.makedirs(recipeDir)
        relative = os.path.relpath(outside, recipeDir)
        for entry in ({'file': os.path.join(outside, 'fix.patch')},
                      {'files': os.path.join(outside, 'fix*.patch')},
                      {'series': os.path.join(outside, 'series')},
                      {'file': os.path.join(relative, 'fix.patch')},
                      {'files': os.path.join(relative, 'fix*.patch')},
                      {'series': os.path.join(relative, 'series')}):
            with self.subTest(entry=entry):
                scm = DummyScm(os.path.join(recipeDir, 'root.yaml'), [entry])
                [patch] = scm.getProperties(False)['patches']
                self.assertEqual(os.path.isabs(patch['file']),
                                 os.path.isabs(next(iter(entry.values()))))
                self.assertEqual(base64.b64decode(patch['__data']),
                                 b'--- a/message\n+++ b/message\n@@ -1 +1 @@\n-old\n+new\n')

    def testStringIsShortcutForSingleFile(self):
        """A plain string is the same as a 'file' entry"""
        self.writePatch('--- a/message\n+++ b/message\n@@ -1 +1 @@\n-old\n+new\n')
        long = self.scm([{'file': 'change.patch'}])
        short = self.scm(['change.patch'])
        self.assertEqual(short.getProperties(False)['patches'],
                         long.getProperties(False)['patches'])

    def testStringShortcutIsAcceptedByScmSchema(self):
        """The SCM schema accepts strings and dicts as patch entries but nothing else"""
        GitScm.SCHEMA.validate({'scm': 'git', 'url': 'https://example.invalid/repo.git',
                                'patches': ['fix.patch', {'file': 'other.patch'}]})
        with self.assertRaises(schema.SchemaError):
            GitScm.SCHEMA.validate({'scm': 'git', 'url': 'https://example.invalid/repo.git',
                                    'patches': [42]})

    def testRejectsNegativePatchStripLevel(self):
        """Negative strip levels are rejected"""
        self.writePatch('--- a/message\n+++ b/message\n@@ -1 +1 @@\n-old\n+first\n')
        with self.assertRaises(ParseError):
            self.scm([{'file': 'change.patch', 'strip': -1}])

    def testModifiedOverlayRefusesInlineReverse(self):
        """Patches are not reversed if the patched files were modified by the user"""
        self.writePatch('--- a/message\n+++ b/message\n@@ -1 +1 @@\n-old\n+first\n')
        old = self.scm([{'file': 'change.patch'}])
        invoker = Invoker(self.workspace)
        asyncio.run(old.invoke(invoker, False))
        with open(os.path.join(self.workspace, 'src', 'message'), 'w', newline='') as f:
            f.write('user edit\n')
        self.assertEqual(self.patchStatus(), 'applied')

        with self.assertRaisesRegex(BuildError, 'Cannot remove patches'):
            asyncio.run(old.switch(invoker, old))
        self.assertEqual(self.patchStatus(), 'applied')

    def testMatchingOverlayFingerprintIsNotModified(self):
        """The status shows applied patches (P) and modifications of patched sources (M)"""
        self.writePatch('--- a/message\n+++ b/message\n@@ -1 +1 @@\n-old\n+first\n')
        scm = self.scm([{'file': 'change.patch'}])
        invoker = Invoker(self.workspace)
        asyncio.run(scm.invoke(invoker, False))
        self.assertEqual(str(scm.status(self.workspace)), 'P')
        with open(os.path.join(self.workspace, 'src', 'message'), 'w', newline='') as f:
            f.write('user edit\n')
        self.assertEqual(str(scm.status(self.workspace)), 'MP')

    def testFingerprintUsesHashCacheNextToWorkspace(self):
        """The fingerprint uses a hash cache next to the workspace, removed with the state"""
        self.writePatch('--- a/message\n+++ b/message\n@@ -1 +1 @@\n-old\n+first\n')
        scm = self.scm([{'file': 'change.patch'}])
        asyncio.run(scm.invoke(Invoker(self.workspace), False))
        cacheDir = os.path.join(self.temp.name, 'patches-cache')
        self.assertEqual(len(os.listdir(cacheDir)), 1)
        self.assertEqual(str(scm.status(self.workspace)), 'P')

        # A modification that keeps the size is still detected.
        with open(os.path.join(self.workspace, 'src', 'message'), 'w', newline='') as f:
            f.write('other\n')
        self.assertEqual(str(scm.status(self.workspace)), 'MP')
        with open(os.path.join(self.workspace, 'src', 'message'), 'w', newline='') as f:
            f.write('first\n')
        self.assertEqual(str(scm.status(self.workspace)), 'P')

        # The cache is removed together with the state.
        scm.postAttic(self.workspace)
        self.assertEqual(os.listdir(cacheDir), [])

    def statusAfterPatchChange(self, *edits):
        """Apply a patch, do the edits and change the patch like a recipe update."""
        self.writePatch('--- a/message\n+++ b/message\n@@ -1 +1 @@\n-old\n+first\n')
        old = self.scm([{'file': 'change.patch'}])
        invoker = Invoker(self.workspace)
        asyncio.run(old.invoke(invoker, False))
        for edit in edits:
            edit()
        self.writePatch('--- a/message\n+++ b/message\n@@ -1 +1 @@\n-old\n+second\n')
        new = self.scm([{'file': 'change.patch'}])
        asyncio.run(new.switch(invoker, old))
        asyncio.run(new.invoke(invoker, False))
        with open(os.path.join(self.workspace, 'src', 'message')) as f:
            self.assertEqual(f.read(), 'second\n')
        return str(new.status(self.workspace))

    def testEditBeforeReapplyingPatchesIsModified(self):
        """A user edit is not hidden by applying changed patches on top of it"""
        self.assertEqual(self.statusAfterPatchChange(
            lambda: self.writeFile('other', 'user edit\n')), 'MP')
        self.assertIsNone(getPatchFingerprint(self.workspace, 'src'))

    def testRevertedEditBeforeReapplyingPatchesIsNotModified(self):
        """Patches applied on pristine sources again are not a modification"""
        self.assertEqual(self.statusAfterPatchChange(
            lambda: self.writeFile('other', 'user edit\n'),
            lambda: os.unlink(os.path.join(self.workspace, 'src', 'other'))), 'P')

    def testEditBeforeScmUpdateIsModified(self):
        """A user edit is not hidden if the patches are applied again after an SCM update"""
        with open(os.path.join(self.workspace, 'src', 'message'), 'w', newline='') as f:
            f.write('old\nkeep\n')
        self.snapshot()
        self.writePatch('--- a/message\n+++ b/message\n@@ -1,2 +1,2 @@\n-old\n+new\n keep\n')
        self.applyOverlay([{'file': 'change.patch'}])
        scm = self.scm([{'file': 'change.patch'}])
        self.assertEqual(str(scm.status(self.workspace)), 'P')

        self.writeFile('other', 'user edit\n')
        scm = UpdatingScm(self.recipe, self.workspace, 'old\nkeep\nupstream\n',
                          [{'file': 'change.patch'}])
        asyncio.run(scm.invoke(Invoker(self.workspace), False))
        self.assertEqual(str(scm.status(self.workspace)), 'MP')

        # The edit is still detected after it was removed. Only a fresh
        # checkout or applying the patches on pristine sources again helps.
        os.unlink(os.path.join(self.workspace, 'src', 'other'))
        self.assertEqual(str(scm.status(self.workspace)), 'MP')
        shutil.rmtree(os.path.join(self.workspace, 'src'))
        shutil.copytree(pristinePath(self.workspace, 'src'), os.path.join(self.workspace, 'src'))
        asyncio.run(scm.invoke(Invoker(self.workspace), True))
        self.assertEqual(str(scm.status(self.workspace)), 'P')

    def testPreCheckFailureIsModified(self):
        """Sources that cannot be checked before applying the patches stay modified"""
        class ErrorScm(DummyScm):
            def _status(self, workspace): return ScmStatus(ScmTaint.error)
        self.writePatch('--- a/message\n+++ b/message\n@@ -1 +1 @@\n-old\n+first\n')
        asyncio.run(ErrorScm(self.recipe, [{'file': 'change.patch'}]).invoke(
            Invoker(self.workspace), False))
        self.assertEqual(self.patchStatus(), 'applied')
        self.assertIsNone(getPatchFingerprint(self.workspace, 'src'))

    def testNestedScmsAreIgnoredIfPassed(self):
        """Nested SCMs are excluded from the fingerprint if their directories are passed"""
        self.writeFile('sub/file', 'nested\n')
        self.snapshot()
        scmDirs = ['src', os.path.join('src', 'sub'), 'other']
        self.writePatch('--- a/message\n+++ b/message\n@@ -1 +1 @@\n-old\n+first\n')
        scm = self.scm([{'file': 'change.patch'}])
        asyncio.run(scm.invoke(Invoker(self.workspace), False, scmDirs))

        # Update of the nested SCM and a new nested SCM
        self.writeFile('sub/file', 'updated\n')
        self.writeFile('new/file', 'new nested\n')
        self.assertEqual(str(scm.status(self.workspace,
            scmDirs + [os.path.join('src', 'new')])), 'P')
        self.assertEqual(str(scm.status(self.workspace, scmDirs)), 'MP')
        self.assertEqual(str(scm.status(self.workspace)), 'MP')

        # A removed nested SCM is not ignored anymore
        shutil.rmtree(os.path.join(self.workspace, 'src', 'new'))
        shutil.rmtree(os.path.join(self.workspace, 'src', 'sub'))
        self.assertEqual(str(scm.status(self.workspace, ['src'])), 'P')
        self.writeFile('sub/file', 'user edit\n')
        self.assertEqual(str(scm.status(self.workspace, ['src'])), 'MP')

    def testOnlyMetadataOfScmIsIgnored(self):
        """Only the meta data declared by the SCM is excluded from the fingerprint"""
        class MetaScm(DummyScm):
            def _getMetadataIgnores(self): return (['CVS'], ['.meta'])
        self.writeFile('dir/file', 'x\n')
        self.snapshot()
        self.writePatch('--- a/message\n+++ b/message\n@@ -1 +1 @@\n-old\n+first\n')
        scm = MetaScm(self.recipe, [{'file': 'change.patch'}])
        asyncio.run(scm.invoke(Invoker(self.workspace), False))
        self.writeFile('.meta/state', 'x\n')
        self.writeFile('CVS/Entries', 'x\n')
        self.writeFile('dir/CVS/Entries', 'x\n')
        self.assertEqual(str(scm.status(self.workspace)), 'P')
        for name, created in (('dir/.meta/file', 'dir/.meta'), ('.git/config', '.git'),
                              ('dir/.svn/x', 'dir/.svn'), ('BaseDirList.txt', None)):
            self.writeFile(name, 'user edit\n')
            self.assertEqual(str(scm.status(self.workspace)), 'MP', name)
            if created:
                shutil.rmtree(os.path.join(self.workspace, 'src', created))
            else:
                os.unlink(os.path.join(self.workspace, 'src', name))
            self.assertEqual(str(scm.status(self.workspace)), 'P', name)

    def testScmCanRefuseUnchangedPatchedState(self):
        """Modified meta data (e.g. staged changes) keeps the M taint"""
        class StagedScm(DummyScm):
            staged = False
            def _status(self, workspace):
                status = super()._status(workspace)
                if self.staged:
                    status.add(ScmTaint.modified_meta, "staged")
                return status
        self.writePatch('--- a/message\n+++ b/message\n@@ -1 +1 @@\n-old\n+first\n')
        scm = StagedScm(self.recipe, [{'file': 'change.patch'}])
        asyncio.run(scm.invoke(Invoker(self.workspace), False))
        self.assertIsNotNone(getPatchFingerprint(self.workspace, 'src'))
        self.assertEqual(str(scm.status(self.workspace)), 'P')
        scm.staged = True
        self.assertEqual(str(scm.status(self.workspace)), 'IMP')

    def audit(self, patches=True, scmDirs=(), cls=DummyAudit):
        """Return the concluded modification state of the audit."""
        extra = {'patches': ['dummy']} if patches else {}
        return asyncio.run(cls.fromDir(self.workspace, 'src', extra, scmDirs)).dump()['modified']

    def testAuditModified(self):
        """Only user modifications are concluded as modified, not clean patches"""
        self.assertFalse(self.audit(False))
        self.writeFile('other', 'user edit\n')
        self.assertTrue(self.audit(False))
        os.unlink(os.path.join(self.workspace, 'src', 'other'))

        self.writePatch('--- a/message\n+++ b/message\n@@ -1 +1 @@\n-old\n+first\n')
        scm = self.scm([{'file': 'change.patch'}])
        asyncio.run(scm.invoke(Invoker(self.workspace), False))
        self.assertFalse(self.audit())
        self.assertTrue(self.audit(False)) # patches are not considered if not declared
        self.writeFile('other', 'user edit\n')
        self.assertTrue(self.audit())

    def testAuditModifiedMetaData(self):
        """Modified meta data is concluded as modified"""
        self.writePatch('--- a/message\n+++ b/message\n@@ -1 +1 @@\n-old\n+first\n')
        asyncio.run(self.scm([{'file': 'change.patch'}]).invoke(Invoker(self.workspace), False))
        class StagedAudit(DummyAudit):
            meta = True
        self.assertTrue(self.audit(cls=StagedAudit))

    def testAuditModifiedAfterPatchChange(self):
        """An edit before the patches were applied again is concluded as modified"""
        self.statusAfterPatchChange(lambda: self.writeFile('other', 'user edit\n'))
        self.assertTrue(self.audit())

    def testAuditModifiedUnknownState(self):
        """An unknown state of the patches is concluded as modified"""
        self.writePatch('--- a/message\n+++ b/message\n@@ -1 +1 @@\n-old\n+new\n')
        with open(os.path.join(self.temp.name, 'bad.patch'), 'w', newline='') as f:
            f.write('--- a/message\n+++ b/message\n@@ -1 +1 @@\n-wrong\n+bad\n')
        run = _Patch.run
        async def failReverse(self, invoker, directory, reverse=False):
            if reverse:
                raise BuildError('simulated failure')
            await run(self, invoker, directory, reverse)
        scm = self.scm([{'file': 'change.patch'}, {'file': 'bad.patch'}])
        with patch.object(_Patch, 'run', failReverse):
            with self.assertRaises(BuildError):
                asyncio.run(scm.invoke(Invoker(self.workspace), False))
        self.assertEqual(self.patchStatus(), 'unknown')
        self.assertTrue(self.audit())

    def testAuditModifiedNestedScms(self):
        """Nested SCMs are not considered if their directories are passed"""
        self.writeFile('sub/file', 'nested\n')
        self.snapshot()
        scmDirs = ['src', os.path.join('src', 'sub')]
        self.writePatch('--- a/message\n+++ b/message\n@@ -1 +1 @@\n-old\n+first\n')
        asyncio.run(self.scm([{'file': 'change.patch'}]).invoke(
            Invoker(self.workspace), False, scmDirs))
        self.writeFile('sub/file', 'updated\n')
        self.assertFalse(self.audit(scmDirs=scmDirs))
        self.assertTrue(self.audit())

    def testAuditModifiedUndetectable(self):
        """SCMs that cannot detect modifications cannot conclude anything"""
        class BlindAudit(DummyAudit):
            async def _scanModified(self, workspace, dir): return None
        self.writeFile('other', 'user edit\n')
        self.assertIsNone(self.audit(cls=BlindAudit))

    def testNestedScmPaths(self):
        """Nested SCM directories are returned relative to the SCM directory"""
        j = os.path.join
        self.assertEqual(nestedScmPaths('.', ['.', 'a', j('a', 'b')]), ['a', j('a', 'b')])
        self.assertEqual(nestedScmPaths('a', ['.', 'a', j('a', 'b'), 'ab', 'b']), ['b'])
        self.assertEqual(nestedScmPaths(j('a', 'b'), [j('a', 'b', 'c', '..', 'd')]), ['d'])
        self.assertEqual(nestedScmPaths('a', []), [])

    def testAddsAndRemovesFileWithReverse(self):
        """A file that is added by a patch is removed again when reversing it"""
        self.writePatch('--- /dev/null\n+++ b/added\n@@ -0,0 +1,2 @@\n+one\n+two\n')
        scm = self.scm([{'file': 'change.patch'}])
        invoker = Invoker(self.workspace)
        asyncio.run(scm.invoke(invoker, False))
        with open(os.path.join(self.workspace, 'src', 'added')) as f:
            self.assertEqual(f.read(), 'one\ntwo\n')
        self.unapply(scm, invoker)
        self.assertFalse(os.path.exists(os.path.join(self.workspace, 'src', 'added')))

    def testAppliesGitRenameAndModeChangeWithReverse(self):
        """Git renames and mode changes are applied and reversed"""
        self.writePatch('diff --git a/message b/renamed\nold mode 100644\nnew mode 100755\n'
                        'similarity index 100%\nrename from message\nrename to renamed\n')
        scm = self.scm([{'file': 'change.patch'}])
        invoker = Invoker(self.workspace)
        asyncio.run(scm.invoke(invoker, False))
        renamed = os.path.join(self.workspace, 'src', 'renamed')
        self.assertEqual(os.listdir(os.path.join(self.workspace, 'src')), ['renamed'])
        if not isWindows(): # no executable bit
            self.assertTrue(os.stat(renamed).st_mode & 0o100)
        self.unapply(scm, invoker)
        self.assertEqual(os.listdir(os.path.join(self.workspace, 'src')), ['message'])

    def testLineEndingsAreNotConverted(self):
        """Patches are applied byte-exactly without converting line endings"""
        crlf = b'--- a/message\r\n+++ b/message\r\n@@ -1 +1 @@\r\n-old\r\n+new\r\n'
        with open(os.path.join(self.temp.name, 'change.patch'), 'wb') as f:
            f.write(crlf)
        message = os.path.join(self.workspace, 'src', 'message')

        # A CRLF patch applies to a CRLF file byte-exactly...
        with open(message, 'wb') as f:
            f.write(b'old\r\n')
        scm = self.scm([{'file': 'change.patch'}])
        invoker = Invoker(self.workspace)
        asyncio.run(scm.invoke(invoker, False))
        with open(message, 'rb') as f:
            self.assertEqual(f.read(), b'new\r\n')
        self.unapply(scm, invoker)
        with open(message, 'rb') as f:
            self.assertEqual(f.read(), b'old\r\n')

        # ...but not to a LF file.
        with open(message, 'wb') as f:
            f.write(b'old\n')
        with self.assertRaises(BuildError):
            asyncio.run(self.scm([{'file': 'change.patch'}]).invoke(invoker, False))
        with open(message, 'rb') as f:
            self.assertEqual(f.read(), b'old\n')

    def testPatchRunsWithUnlocalizedOutputAndWithoutRecipeEnvironment(self):
        """GNU patch runs with untranslated messages and without the recipe environment"""
        self.writePatch('--- a/message\n+++ b/message\n@@ -1 +1 @@\n-old\n+new\n')
        calls = []
        class RecordingInvoker(Invoker):
            async def runCommand(self, args, cwd=None, **kwargs):
                calls.append(kwargs)
                return await super().runCommand(args, cwd, **kwargs)
        asyncio.run(self.scm([{'file': 'change.patch'}]).invoke(
            RecordingInvoker(self.workspace), False))
        self.assertEqual(len(calls), 2)
        self.assertTrue(all(c['env'] == {'LC_ALL': 'C'} and c['specEnv'] is False
                            for c in calls))

    def gitScm(self, patches=None):
        spec = {'scm': 'git', 'url': 'https://example.invalid/repo.git',
                'recipe': self.recipe, '__source': 'test', 'dir': 'src'}
        if patches is not None:
            spec['patches'] = resolve(self.recipe, patches)
        return GitScm(spec)

    def testScmWithoutPatchesIsNotAffected(self):
        """Properties, audit records and digests of SCMs without patches stay unchanged"""
        plain = self.gitScm()
        self.assertNotIn('patches', plain.getProperties(False))
        self.assertNotIn('patches', plain.getAuditSpec()[2])
        self.assertNotIn('patch', plain.asDigestScript())

        self.writePatch('--- a/message\n+++ b/message\n@@ -1 +1 @@\n-old\n+first\n')
        patched = self.gitScm([{'file': 'change.patch'}])
        self.assertTrue(patched.asDigestScript().startswith(
            plain.asDigestScript() + ' patch-format '))
        [manifest] = patched.getAuditSpec()[2]['patches']
        self.assertEqual(manifest['path'], 'change.patch')
        self.assertEqual(manifest['strip'], 1)
        self.assertEqual(base64.b64decode(manifest['data']),
                         b'--- a/message\n+++ b/message\n@@ -1 +1 @@\n-old\n+first\n')
        self.assertIn('__data', patched.getProperties(False)['patches'][0])
        self.assertNotIn('__data', patched.getProperties(False, True)['patches'][0])

    def testChangedAddedOrRemovedPatchesAreSwitchedInline(self):
        """Changed, added or removed patches change the digest but allow an inline switch"""
        self.writePatch('--- a/message\n+++ b/message\n@@ -1 +1 @@\n-old\n+first\n')
        old = self.gitScm([{'file': 'change.patch'}])
        self.writePatch('--- a/message\n+++ b/message\n@@ -1 +1 @@\n-old\n+second\n')
        new = self.gitScm([{'file': 'change.patch'}])
        self.assertNotEqual(old.asDigestScript(), new.asDigestScript())
        self.assertTrue(new.canSwitch(old))
        self.assertTrue(new.canSwitch(self.gitScm()))
        self.assertTrue(self.gitScm().canSwitch(new))

    def testRemovedPatchesAreReversedOnUpdate(self):
        """Patches that are removed from the recipe are reversed"""
        self.writePatch('--- a/message\n+++ b/message\n@@ -1 +1 @@\n-old\n+new\n')
        self.applyOverlay([{'file': 'change.patch'}])
        invoker = Invoker(self.workspace)
        plain = self.scm(None)
        asyncio.run(plain.switch(invoker, plain))
        self.assertIsNone(self.patchStatus())
        with open(os.path.join(self.workspace, 'src', 'message')) as f:
            self.assertEqual(f.read(), 'old\n')

    def testJenkinsUsesSerializedPreRunOverlay(self):
        """Jenkins jobs carry the content of the patches"""
        self.writePatch('--- a/message\n+++ b/message\n@@ -1 +1 @@\n-old\n+first\n')
        scm = self.scm([{'file': 'change.patch'}])
        self.assertFalse(scm.hasJenkinsPlugin())
        self.assertIn('__data', scm.getProperties(True)['patches'][0])

    def testJenkinsPluginIsNotUsedWithPatches(self):
        """SCMs with patches are not checked out by a Jenkins plugin"""
        self.writePatch('--- a/message\n+++ b/message\n@@ -1 +1 @@\n-old\n+first\n')
        self.assertTrue(PluginScm(self.recipe, None).hasJenkinsPlugin())
        self.assertFalse(PluginScm(self.recipe, [{'file': 'change.patch'}]).hasJenkinsPlugin())
        self.assertTrue(self.gitScm().hasJenkinsPlugin())
        self.assertFalse(self.gitScm([{'file': 'change.patch'}]).hasJenkinsPlugin())

    def applyOverlay(self, patches):
        """Apply the patches like a previous checkout did."""
        asyncio.run(self.scm(patches).invoke(Invoker(self.workspace), False))
        self.assertEqual(self.patchStatus(), 'applied')

    def testUntouchedCheckoutKeepsAppliedOverlay(self):
        """Applied patches are kept if the SCM does not update the checkout"""
        self.writePatch('--- a/message\n+++ b/message\n@@ -1 +1 @@\n-old\n+new\n')
        self.applyOverlay([{'file': 'change.patch'}])
        invoker = Invoker(self.workspace)
        scm = UpdatingScm(self.recipe, self.workspace, None, [{'file': 'change.patch'}])
        asyncio.run(scm.invoke(invoker, False))
        self.assertEqual(invoker.commands, [])
        with open(os.path.join(self.workspace, 'src', 'message')) as f:
            self.assertEqual(f.read(), 'new\n')

    def testScmUpdateWorksOnPristineSourcesAndReappliesOverlay(self):
        """SCM updates work on the pristine sources and the patches are applied again afterwards"""
        with open(os.path.join(self.workspace, 'src', 'message'), 'w', newline='') as f:
            f.write('old\nkeep\n')
        self.writePatch('--- a/message\n+++ b/message\n@@ -1,2 +1,2 @@\n-old\n+new\n keep\n')
        self.applyOverlay([{'file': 'change.patch'}])
        scm = UpdatingScm(self.recipe, self.workspace, 'old\nkeep\nupstream\n',
                          [{'file': 'change.patch'}])
        asyncio.run(scm.invoke(Invoker(self.workspace), False))
        self.assertEqual(scm.seen, 'old\nkeep\n')
        with open(os.path.join(self.workspace, 'src', 'message')) as f:
            self.assertEqual(f.read(), 'new\nkeep\nupstream\n')

    def testFreshCheckoutAppliesOverlayAfterScm(self):
        """The patches are applied after the SCM checkout"""
        self.writePatch('--- a/message\n+++ b/message\n@@ -1 +1 @@\n-old\n+new\n')
        scm = UpdatingScm(self.recipe, self.workspace, 'old\n', [{'file': 'change.patch'}])
        asyncio.run(scm.invoke(Invoker(self.workspace), False))
        self.assertEqual(scm.seen, 'old\n')
        with open(os.path.join(self.workspace, 'src', 'message')) as f:
            self.assertEqual(f.read(), 'new\n')

    def testFailedOverlayRemovalKeepsCompleteStackApplied(self):
        """If patches cannot be removed, the stack stays applied and the SCM is not updated"""
        with open(os.path.join(self.workspace, 'src', 'other'), 'w', newline='') as f:
            f.write('old\n')
        self.writePatch('--- a/message\n+++ b/message\n@@ -1 +1 @@\n-old\n+new\n')
        with open(os.path.join(self.temp.name, 'other.patch'), 'w', newline='') as f:
            f.write('--- a/other\n+++ b/other\n@@ -1 +1 @@\n-old\n+new\n')
        patches = [{'file': 'change.patch'}, {'file': 'other.patch'}]
        self.applyOverlay(patches)
        with open(os.path.join(self.workspace, 'src', 'message'), 'w', newline='') as f:
            f.write('user edit\n')

        scm = UpdatingScm(self.recipe, self.workspace, 'upstream\n', patches)
        with self.assertRaisesRegex(BuildError, 'Cannot remove patches'):
            asyncio.run(scm.invoke(Invoker(self.workspace), False))
        self.assertIsNone(scm.seen)
        with open(os.path.join(self.workspace, 'src', 'message')) as f:
            self.assertEqual(f.read(), 'user edit\n')
        with open(os.path.join(self.workspace, 'src', 'other')) as f:
            self.assertEqual(f.read(), 'new\n')

    def testAtticForgetsPatchesOfNestedDirectories(self):
        """Moving a directory to the attic forgets the patches of nested directories too"""
        self.writePatch('--- a/message\n+++ b/message\n@@ -1 +1 @@\n-old\n+new\n')
        self.applyOverlay([{'file': 'change.patch'}])
        other = DummyScm(self.recipe, [{'file': 'change.patch'}], directory='other')
        os.makedirs(os.path.join(self.workspace, 'other'))
        with open(os.path.join(self.workspace, 'other', 'message'), 'w', newline='') as f:
            f.write('old\n')
        asyncio.run(other.invoke(Invoker(self.workspace), False))

        # The parent directory is moved to the attic. Its new checkout brings
        # back the pristine nested directory before the nested SCM runs.
        DummyScm(self.recipe, directory='.').postAttic(self.workspace)
        self.assertIsNone(self.patchStatus())
        self.assertIsNone(getPatchStatus(self.workspace, 'other'))
        with open(os.path.join(self.workspace, 'src', 'message'), 'w', newline='') as f:
            f.write('old\n')
        asyncio.run(self.scm([{'file': 'change.patch'}]).invoke(Invoker(self.workspace), False))
        with open(os.path.join(self.workspace, 'src', 'message')) as f:
            self.assertEqual(f.read(), 'new\n')

    def testAtticKeepsPatchesOfSiblingDirectories(self):
        """Moving a directory to the attic keeps the patches of other directories"""
        self.writePatch('--- a/message\n+++ b/message\n@@ -1 +1 @@\n-old\n+new\n')
        self.applyOverlay([{'file': 'change.patch'}])
        DummyScm(self.recipe, directory='sr').postAttic(self.workspace)
        DummyScm(self.recipe, directory='src/sub').postAttic(self.workspace)
        self.assertEqual(self.patchStatus(), 'applied')
        DummyScm(self.recipe, directory='src').postAttic(self.workspace)
        self.assertIsNone(self.patchStatus())

    def testFreshWorkspaceForgetsStalePatchState(self):
        """A fresh checkout ignores the patch state of a previous workspace"""
        self.writePatch('--- a/message\n+++ b/message\n@@ -1 +1 @@\n-old\n+new\n')
        self.applyOverlay([{'file': 'change.patch'}])
        # The workspace was removed and the SCM did a fresh checkout.
        with open(os.path.join(self.workspace, 'src', 'message'), 'w', newline='') as f:
            f.write('old\n')
        asyncio.run(self.scm([{'file': 'change.patch'}]).invoke(Invoker(self.workspace), True))
        with open(os.path.join(self.workspace, 'src', 'message')) as f:
            self.assertEqual(f.read(), 'new\n')

