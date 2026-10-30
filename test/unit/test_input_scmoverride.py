# Bob build tool
# Copyright (C) 2016  Jan Klötzke
#
# SPDX-License-Identifier: GPL-3.0-or-later

from unittest import TestCase
import os
import yaml

from bob.errors import ParseError
from bob.scm import ScmOverride
from bob.stringparser import Env

# The config directory is always absolute in the native format. See
# RecipeSet.__parseUserConfig().
CONFIG_DIR = os.path.abspath("/config/dir")

class TestScmOverride(TestCase):

    def setUp(self):
        self.scm = {
            'scm' : "git",
            'url' : "git@git.com:foo/bar.git",
            'branch' : "develop"
        }

    def testDel(self):
        """Test to delete a key"""
        o = ScmOverride({ 'del' : [ 'branch' ] })
        match, scm = o.mangle(self.scm, Env())
        self.assertEqual(scm, {
            'scm' : "git",
            'url' : "git@git.com:foo/bar.git",
        })

        o = ScmOverride({ 'del' : [ "${DEL}" ] })
        e = Env({"DEL" : "branch"})
        match, scm = o.mangle(self.scm, e)
        self.assertEqual(scm, {
            'scm' : "git",
            'url' : "git@git.com:foo/bar.git",
        })
    def testAdd(self):
        """Test to add a new key"""
        o = ScmOverride({ 'set' : { 'commit' : '1234' } })
        match, scm = o.mangle(self.scm, Env())
        self.assertEqual(scm, {
            'scm' : "git",
            'url' : "git@git.com:foo/bar.git",
            'branch' : "develop",
            'commit' : "1234"
        }
        )
        o = ScmOverride({ 'set' : { 'commit' : "${COMMIT}" } })
        e = Env({"COMMIT" : "4321"})
        match, scm = o.mangle(self.scm, e)
        self.assertEqual(scm, {
            'scm' : "git",
            'url' : "git@git.com:foo/bar.git",
            'branch' : "develop",
            'commit' : "4321"
        })
    def testOverwrite(self):
        """Test to overwrite existing key"""
        o = ScmOverride({ 'set' : { 'branch' : "master" } })
        match, scm = o.mangle(self.scm, Env())
        self.assertEqual(scm, {
            'scm' : "git",
            'url' : "git@git.com:foo/bar.git",
            'branch' : "master"
        })

        # test substitution
        o = ScmOverride({'set' : { 'branch' : "${BRANCH}" } })
        e = Env({"BRANCH" : "master"})
        match, scm = o.mangle(self.scm, e)
        self.assertEqual(scm, {
            'scm' : "git",
            'url' : "git@git.com:foo/bar.git",
            'branch' : "master"
        })

    def testReplace(self):
        """Test replacement via regex"""
        o = ScmOverride({
            'replace' : {
                'url' : {
                    'pattern'     : "@.*:",
                    'replacement' : "@acme.test:"
                }
            }
        })
        match, scm = o.mangle(self.scm, Env())
        self.assertEqual(scm, {
            'scm' : "git",
            'url' : "git@acme.test:foo/bar.git",
            'branch' : "develop"
        })

        # no string substitution without substituteReplace
        o = ScmOverride({
            'replace' : {
                'url' : {
                    'pattern'     : "^git@([^:]+):",
                    'replacement' : "https://\\1/${PREFIX}/"
                }
            }
        })
        match, scm = o.mangle(self.scm, Env({"PREFIX" : "mirror"}))
        self.assertTrue(match)
        self.assertEqual(scm['url'], "https://git.com/${PREFIX}/foo/bar.git")

        # regex anchor works verbatim by default
        o = ScmOverride({
            'replace' : {
                'url' : {
                    'pattern'     : "\\.git$",
                    'replacement' : ".hg"
                }
            }
        })
        match, scm = o.mangle(self.scm, Env())
        self.assertEqual(scm['url'], "git@git.com:foo/bar.hg")

    def testReplaceSubstitute(self):
        """Test string substitution with substituteReplace enabled"""
        o = ScmOverride({
            'replace' : {
                'url' : {
                    'pattern'     : "@${OLD}:",
                    'substituteReplace' : True,
                    'replacement' : "@${NEW}:"
                }
            }
        })
        e = Env({"OLD" : "git.com", "NEW" : "acme.test"})
        match, scm = o.mangle(self.scm, e)
        self.assertEqual(scm, {
            'scm' : "git",
            'url' : "git@acme.test:foo/bar.git",
            'branch' : "develop"
        })

        # literal '$' and '\' must be escaped in the pattern
        o = ScmOverride({
            'replace' : {
                'url' : {
                    'pattern'     : "^git@([^:]+):(.*)\\\\.git\\$",
                    'substituteReplace' : True,
                    'replacement' : "https://\\\\1/${PREFIX}/\\\\2.${EXT}"
                }
            }
        })
        match, scm = o.mangle(self.scm, Env({"PREFIX" : "mirror", "EXT" : "hg"}))
        self.assertEqual(scm['url'], "https://git.com/mirror/foo/bar.hg")

    def testReplaceInvalid(self):
        """Test that invalid regexes are handled gracefully"""
        with self.assertRaises(ParseError):
            o = ScmOverride({
                'replace' : {
                    'url' : {
                        'pattern'     : "*",
                        'replacement' : "foo"
                    }
                }
            })
            o.mangle(self.scm, Env())

    def testMatch(self):
        """Test matching (multiple) keys"""

        # match single key
        o = ScmOverride({
            'match' : { 'branch' : "develop" },
            'set' : { 'branch' : "master" }
        })
        match, scm = o.mangle(self.scm, Env())
        self.assertEqual(scm, {
            'scm' : "git",
            'url' : "git@git.com:foo/bar.git",
            'branch' : "master"
        })

        # mismatch single key
        o = ScmOverride({
            'match' : { 'branch' : "upstream" },
            'set' : { 'branch' : "master" }
        })
        match, scm = o.mangle(self.scm, Env())
        self.assertEqual(scm, {
            'scm' : "git",
            'url' : "git@git.com:foo/bar.git",
            'branch' : "develop"
        })

        # match multiple keys
        o = ScmOverride({
            'match' : {
                'branch' : "develop",
                'url' : "git@git.com:foo/bar.git",
            },
            'set' : { 'branch' : "master" }
        })
        match, scm = o.mangle(self.scm, Env())
        self.assertEqual(scm, {
            'scm' : "git",
            'url' : "git@git.com:foo/bar.git",
            'branch' : "master"
        })

        # mismatch one out of two keys
        o = ScmOverride({
            'match' : {
                'branch' : "develop",
                'url' : "asdfadgag",
            },
            'set' : { 'branch' : "master" }
        })
        match, scm = o.mangle(self.scm, Env())
        self.assertEqual(scm, {
            'scm' : "git",
            'url' : "git@git.com:foo/bar.git",
            'branch' : "develop"
        })

        # test substitution
        o = ScmOverride({'match' : {
                'url' : "git@${SERVER}:foo/${NAME}.git",
            },
            'set' : { 'branch' : "master" }
        })
        e = Env({"SERVER" : "git.com", "NAME" : "bar"})
        match, scm = o.mangle(self.scm, e)
        self.assertEqual(match, True)
        self.assertEqual(scm, {
            'scm' : "git",
            'url' : "git@git.com:foo/bar.git",
            'branch' : "master"
        })


    def testMatchGlob(self):
        """Test that matching uses globbing"""
        o = ScmOverride({
            'match' : { 'url' : "*git.com*" },
            'set' : { 'url' : "mirror" }
        })
        match, scm = o.mangle(self.scm, Env())
        self.assertEqual(scm, {
            'scm' : "git",
            'url' : "mirror",
            'branch' : "develop"
        })

    def testDump(self):
        """Test that a scmOverride correctly converts back to yaml"""
        spec = {
            'match' : { 'url' : "*git.com*" },
            'set' : { 'url' : "mirror", "branch" : "feature" },
            'del' : [ 'tag', 'commit' ],
            'replace' : {
                "url" : {
                    "pattern" : "pattern",
                    "replacement" : "replacement",
                }
            }
        }

        o = ScmOverride(spec)
        self.assertEqual(spec, yaml.load(str(o), Loader=yaml.Loader))

    def testHashableNestedValue(self):
        """A scmOverride with a nested dict value (e.g. url SCM headers) must
        still be hashable. The builder collects active overrides in a set()."""
        o = ScmOverride({
            'match' : { 'url' : "https://gitea.example.com/*" },
            'set' : { 'headers' : { 'Authorization' : "token 1234" } },
        })
        # Must not raise "unhashable type: 'dict'".
        self.assertIn(o, { o })

        # Equal overrides hash equally, unequal ones stay distinct.
        same = ScmOverride({
            'match' : { 'url' : "https://gitea.example.com/*" },
            'set' : { 'headers' : { 'Authorization' : "token 1234" } },
        })
        other = ScmOverride({
            'match' : { 'url' : "https://gitea.example.com/*" },
            'set' : { 'headers' : { 'Authorization' : "token 4321" } },
        })
        self.assertEqual(hash(o), hash(same))
        self.assertEqual(len({ o, same, other }), 2)

    def testSetPatches(self):
        """Patch file names are substituted. The strip level is kept."""
        o = ScmOverride({ 'set' : { 'patches' : [
            "${P}/a.patch",
            { 'file' : "${P}/b.patch", 'strip' : 0 },
            { 'series' : "${P}/series" },
        ] } })
        match, scm = o.mangle(self.scm, Env({"P" : "fixes"}))
        self.assertEqual(scm['patches'], [
            "fixes/a.patch",
            { 'file' : "fixes/b.patch", 'strip' : 0 },
            { 'series' : "fixes/series" },
        ])

    def testSetPatchesRelativeToConfig(self):
        """Relative patches of user configs are made absolute after substitution"""
        o = ScmOverride({ 'set' : { 'patches' : [ "${P}/a.patch" ] },
                          ScmOverride.PATCH_DIR : CONFIG_DIR })
        match, scm = o.mangle(self.scm, Env({"P" : "fixes"}))
        self.assertEqual(scm['patches'], [ os.path.join(CONFIG_DIR, "fixes/a.patch") ])
        absDir = os.path.abspath("/abs")
        match, scm = o.mangle(self.scm, Env({"P" : absDir}))
        self.assertEqual(scm['patches'], [ absDir + "/a.patch" ])

        # The directory is part of the identity of the override
        other = ScmOverride({ 'set' : { 'patches' : [ "${P}/a.patch" ] },
                              ScmOverride.PATCH_DIR : "/other/dir" })
        self.assertNotEqual(o, other)
        restored = ScmOverride.__new__(ScmOverride)
        restored.__setstate__(o.__getstate__())
        self.assertEqual(o, restored)

    def testMangleNestedValue(self):
        """A nested dict value is injected verbatim into the matched SCM."""
        o = ScmOverride({
            'match' : { 'scm' : "url" },
            'set' : { 'headers' : { 'Authorization' : "token 1234" } },
        })
        scm = { 'scm' : "url", 'url' : "https://gitea.example.com/x.tar" }
        match, mangled = o.mangle(scm, Env())
        self.assertTrue(match)
        self.assertEqual(mangled['headers'], { 'Authorization' : "token 1234" })
