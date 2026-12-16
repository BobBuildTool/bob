# Bob build tool
# Copyright (C) 2016 BobBuildTool team
#
# SPDX-License-Identifier: GPL-3.0-or-later

from unittest import TestCase, skipIf

import asyncio
import os
import subprocess
import sys
import tempfile

from bob.scm import SvnAudit, SvnScm, ScmTaint
from bob.utils import emptyDirectory, isMsys

if sys.platform == "win32":
    def makeUrl(path):
        return 'file:///' + path.replace("\\", "/")
else:
    def makeUrl(path):
        return 'file://' + path

@skipIf(isMsys(), "svnadmin fails on MSYS")
class TestSvnScmStatus(TestCase):

    @classmethod
    def setUpClass(cls):
        cls.repodir_root = tempfile.TemporaryDirectory()
        cls.repodir = os.path.join(cls.repodir_root.name, 'bobSvnTest')

        with tempfile.TemporaryDirectory() as tmp:
            # create template that is imported into svn repo
            with open(os.path.join(tmp, "test.txt"), "w") as f:
                f.write("dummy")
            # setup repo
            subprocess.check_call(['svnadmin', 'create', 'bobSvnTest'],
                cwd=cls.repodir_root.name)
            # import some files (bob's test director)
            subprocess.check_call(['svn', 'import', tmp,
                makeUrl(cls.repodir) + '/trunk', '-m', "Initial Import"],
                cwd=tempfile.gettempdir())

    @classmethod
    def tearDownClass(cls):
        cls.repodir_root.cleanup()

    def setUp(self):
        self.__repodir_local = tempfile.TemporaryDirectory()
        self.repodir_local = self.__repodir_local.name

        # clone the repo
        subprocess.check_call(['svn', 'co', makeUrl(self.repodir) + '/trunk',
            self.repodir_local], cwd=tempfile.gettempdir())

    def tearDown(self):
        self.__repodir_local.cleanup()

    def statusSvnScm(self, spec = {}):
        s = { 'scm' : "svn", 'url' : makeUrl(self.repodir) + '/trunk',
            'recipe' : "foo.yaml#0", '__source' : "Recipe foo" }
        s.update(spec)
        return SvnScm(s).status(self.repodir_local)

    def testClean(self):
        s = self.statusSvnScm()
        self.assertEqual(s.flags, set())
        self.assertTrue(s.clean)

    def testNonExisting(self):
        emptyDirectory(self.repodir_local)
        s = self.statusSvnScm()
        self.assertEqual(s.flags, {ScmTaint.error})
        self.assertTrue(s.error)

    def testModified(self):
        with open(os.path.join(self.repodir_local, "test.txt"), "w") as f:
            f.write("test modified")
        s = self.statusSvnScm()
        self.assertEqual(s.flags, {ScmTaint.modified})
        self.assertTrue(s.dirty)

    def svn(self, *args):
        subprocess.check_call(['svn', '-q'] + list(args), cwd=self.repodir_local)

    def write(self, name, content):
        with open(os.path.join(self.repodir_local, name), "w") as f:
            f.write(content)

    def testModifiedFiles(self):
        """Modified, missing and unversioned files are file modifications"""
        self.write("test.txt", "test modified")
        self.write("new.txt", "new")
        self.assertEqual(self.statusSvnScm().flags, {ScmTaint.modified})
        os.unlink(os.path.join(self.repodir_local, "test.txt"))
        self.assertEqual(self.statusSvnScm().flags, {ScmTaint.modified})

    def testModifiedMeta(self):
        """Property changes and scheduled changes modify the meta data"""
        self.svn('propset', 'foo', 'bar', 'test.txt')
        s = self.statusSvnScm()
        self.assertEqual(s.flags, {ScmTaint.modified_meta})
        self.assertTrue(s.dirty)
        self.svn('revert', 'test.txt')
        self.assertTrue(self.statusSvnScm().clean)

        self.svn('propset', 'foo', 'bar', '.')
        self.assertEqual(self.statusSvnScm().flags, {ScmTaint.modified_meta})
        self.svn('revert', '.')

        self.write("new.txt", "new")
        self.svn('add', 'new.txt')
        self.assertEqual(self.statusSvnScm().flags,
                         {ScmTaint.modified, ScmTaint.modified_meta})
        self.svn('revert', 'new.txt')
        self.assertEqual(self.statusSvnScm().flags, {ScmTaint.modified})
        os.unlink(os.path.join(self.repodir_local, "new.txt"))

        self.svn('rm', '--keep-local', 'test.txt')
        self.assertEqual(self.statusSvnScm().flags,
                         {ScmTaint.modified, ScmTaint.modified_meta})

    def testAuditModified(self):
        """The audit concludes modified files and meta data"""
        def modified():
            return asyncio.run(SvnAudit.fromDir(self.repodir_local, '.', {})).dump()['modified']
        self.assertFalse(modified())
        self.write("test.txt", "test modified")
        self.assertTrue(modified())
        self.svn('revert', 'test.txt')
        self.assertFalse(modified())
        self.svn('propset', 'foo', 'bar', 'test.txt')
        self.assertTrue(modified())

    def testRevision(self):
        s = self.statusSvnScm({ 'revision' : '2' })
        self.assertEqual(s.flags, {ScmTaint.switched})
        self.assertTrue(s.dirty)

    def testUrl(self):
        s = self.statusSvnScm({ 'url' : makeUrl(self.repodir) + '/branches/abc' })
        self.assertEqual(s.flags, {ScmTaint.switched})
        self.assertTrue(s.dirty)

