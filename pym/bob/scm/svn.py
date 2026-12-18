# Bob build tool
# Copyright (C) 2016  Jan Klötzke
#
# SPDX-License-Identifier: GPL-3.0-or-later

from ..errors import BuildError
from ..stringparser import IfExpression
from ..utils import joinLines, check_output
from .scm import Scm, ScmAudit, ScmTaint, ScmStatus
from .patch import AUDIT_PATCHES_SCHEMA, PATCHES_SCHEMA
from shlex import quote
from textwrap import indent
import os, os.path
import re
import schema
import shutil
import subprocess
from xml.etree import ElementTree

# The 'item' of the status of an entry tells if files are modified. Some of
# them modify the meta data too. Unknown items modify both.
SVN_UNMODIFIED_ITEMS = frozenset(('normal', 'none', 'external', 'ignored'))
SVN_FILE_ITEMS = frozenset(('added', 'conflicted', 'deleted', 'incomplete', 'missing',
                            'modified', 'obstructed', 'replaced', 'unversioned'))
SVN_META_ITEMS = frozenset(('added', 'conflicted', 'deleted', 'incomplete', 'replaced'))
SVN_META_ATTRIBUTES = ('tree-conflicted', 'wc-locked', 'switched', 'copied')

def classifySvnStatus(xml):
    """Classify the output of 'svn status --xml'.

    Returns if files are modified and the list of meta data modifications
    (e.g. properties, scheduled additions or removals) with their reasons.
    """
    files = False
    meta = []
    for entry in ElementTree.fromstring(xml).iter('entry'):
        wcStatus = entry.find('wc-status')
        if wcStatus is None: continue
        item = wcStatus.get('item')
        props = wcStatus.get('props')
        known = item in SVN_UNMODIFIED_ITEMS or item in SVN_FILE_ITEMS
        if item in SVN_FILE_ITEMS or not known:
            files = True
        reasons = []
        if item in SVN_META_ITEMS or not known:
            reasons.append(item)
        if props not in ('none', 'normal'):
            reasons.append("properties " + str(props))
        reasons.extend(a for a in SVN_META_ATTRIBUTES if wcStatus.get(a) == 'true')
        if reasons:
            meta.append("{}: {}".format(entry.get('path'), ", ".join(reasons)))
    return (files, meta)


class SvnScm(Scm):

    __DEFAULTS = {
        schema.Optional('sslVerify') : bool,
    };

    __SCHEMA = {
        'scm' : 'svn',
        'url' : str,
        schema.Optional('revision') : schema.Or(int, str),
    }

    DEFAULTS = {
        **__DEFAULTS,
        schema.Optional('dir') : str,
        schema.Optional('patches') : PATCHES_SCHEMA,
    }

    SCHEMA = schema.Schema({
        **__SCHEMA,
        **DEFAULTS,
        schema.Optional('if') : schema.Or(str, IfExpression),
    })

    # Layers have no "dir" and no "if"
    LAYERS_SCHEMA = schema.Schema({
        **__SCHEMA,
        **__DEFAULTS,
    })

    MIRRORS_SCHEMA = schema.Schema({
        'scm' : 'svn',
        'url' : re.compile,
        'mirror' : str,
    })

    DEFAULT_VALUES = {
        "dir" : ".",
        "sslVerify" : True,
    }

    def __init__(self, spec, overrides=[], preMirrors=[], fallbackMirrors=[]):
        super().__init__(spec, overrides)
        self.__url = spec["url"]
        self.__dir = spec.get("dir", ".")
        self.__revision = spec.get("revision")
        self.__sslVerify = spec.get('sslVerify', True)
        self.__preMirrors = preMirrors
        self.__fallbackMirrors = fallbackMirrors
        self.__preMirrorsUrls = spec.get("preMirrors")
        self.__fallbackMirrorsUrls = spec.get("fallbackMirrors")

    def getProperties(self, isJenkins, pretty=False):
        ret = super().getProperties(isJenkins, pretty)
        ret.update({
            'scm' : 'svn',
            "url" : self.__url,
            "dir" : self.__dir,
            'sslVerify' : self.__sslVerify,
            'preMirrors' : self.__getPreMirrors(),
            'fallbackMirrors' : self.__getFallbackMirrors(),
        })
        if self.__revision:
            ret["revision"] = self.__revision

        if pretty:
            ret = { k : v for k, v in ret.items()
                    if v is not None and v != self.DEFAULT_VALUES.get(k) }

        return ret

    def __applyMirrors(self, mirrors):
        return [ re.sub(m['url'], m['mirror'], self.__url)
                 for m in mirrors
                 if m['scm'] == 'svn' and re.match(m['url'], self.__url) ]

    def __getPreMirrors(self):
        ret = self.__preMirrorsUrls
        if ret is None:
            ret = self.__preMirrorsUrls = self.__applyMirrors(self.__preMirrors)
        return ret

    def __getFallbackMirrors(self):
        ret = self.__fallbackMirrorsUrls
        if ret is None:
            ret = self.__fallbackMirrorsUrls = self.__applyMirrors(self.__fallbackMirrors)
        return ret

    def _getCandidateUrls(self):
        return self.__getPreMirrors() + [self.__url] + self.__getFallbackMirrors()

    async def _invoke(self, invoker, workspaceCreated):
        options = [ "--non-interactive" ]
        if not self.__sslVerify:
            options += [ "--trust-server-cert-failures=unknown-ca,cn-mismatch,expired,not-yet-valid,other" ]
        if self.__revision:
            options += [ "-r", str(self.__revision) ]

        if os.path.isdir(invoker.joinPath(self.__dir, ".svn")):
            if "/tags/" not in self.__url:
                await self._prepareUpdate(invoker)
                await invoker.checkCommand(["svn", "up"] + options, cwd=self.__dir)
        else:
            err = None
            for url in self._getCandidateUrls():
                if err:
                    invoker.warn(f"Checkout from '{err}' failed! Trying '{url}' next...")
                ret = await invoker.callCommand(["svn", "co"] + options + [url, self.__dir])
                if ret == 0:
                    break
                svnDir = invoker.joinPath(self.__dir, ".svn")
                if os.path.isdir(svnDir):
                    shutil.rmtree(svnDir)
                err = url
            else:
                invoker.fail("Checkout of '{}' failed!".format(err))

    def _asDigestScript(self):
        """Return forward compatible stable string describing this svn module.

        The module is represented as "url[@rev] > dir".
        """
        return (self.__url + ( ("@"+str(self.__revision)) if self.__revision else "" ) + " > "
                + self.__dir)

    def asJenkins(self, workPath, config):
        scm = ElementTree.Element("scm", attrib={
            "class" : "hudson.scm.SubversionSCM",
            "plugin" : "subversion@2.4.5",
        })

        locations = ElementTree.SubElement(scm, "locations")
        location = ElementTree.SubElement(locations,
            "hudson.scm.SubversionSCM_-ModuleLocation")

        url = self.__url
        if self.__revision:
            url += ( "@" + str(self.__revision) )

        ElementTree.SubElement(location, "remote").text = url
        credentialsId = ElementTree.SubElement(location, "credentialsId")
        if config.credentials: credentialsId.text = config.credentials
        ElementTree.SubElement(location, "local").text = (
            os.path.normpath(os.path.join(workPath, self.__dir)) )
        ElementTree.SubElement(location, "depthOption").text = "infinity"
        ElementTree.SubElement(location, "ignoreExternalsOption").text = "true"

        ElementTree.SubElement(scm, "excludedRegions")
        ElementTree.SubElement(scm, "includedRegions")
        ElementTree.SubElement(scm, "excludedUsers")
        ElementTree.SubElement(scm, "excludedRevprop")
        ElementTree.SubElement(scm, "excludedCommitMessages")
        ElementTree.SubElement(scm, "workspaceUpdater",
            attrib={"class":"hudson.scm.subversion.UpdateUpdater"})
        ElementTree.SubElement(scm, "ignoreDirPropChanges").text = "false"
        ElementTree.SubElement(scm, "filterChangelog").text = "false"

        return scm

    def getDirectory(self):
        return self.__dir

    def isDeterministic(self):
        return str(self.__revision).isnumeric()

    def _hasJenkinsPlugin(self):
        # The Jenkins plugin does not support mirrors. Fall back to direct
        # execution in this case.
        if self.__getPreMirrors() or self.__getFallbackMirrors():
            return False

        return True

    def callSubversion(self, workspacePath, *args):
        cmdLine = ['svn']
        cmdLine.extend(args)
        cwd = os.path.join(workspacePath, self.__dir)
        try:
            output = subprocess.check_output(cmdLine, cwd=cwd,
                universal_newlines=True, errors='replace', stderr=subprocess.DEVNULL)
        except subprocess.CalledProcessError as e:
            raise BuildError("svn error:\n Directory: '{}'\n Command: '{}'\n'{}'".format(
                cwd, " ".join(cmdLine), e.output.rstrip()))
        except OSError as e:
            raise BuildError("Error calling svn: " + str(e))
        return output.strip()

    def _getMetadataIgnores(self):
        return SvnAudit.METADATA_IGNORES

    def __statusModified(self, workspacePath, status, output):
        """Add the modifications of files and meta data.

        The plain status output is shown as file modifications. The meta data
        modifications (e.g. properties, scheduled additions or removals) are
        taken from the XML output.
        """
        files, meta = classifySvnStatus(self.callSubversion(workspacePath, 'status', '--xml'))
        if files:
            status.add(ScmTaint.modified, joinLines("> modified:", indent(output, '   ')))
        if meta:
            status.add(ScmTaint.modified_meta, joinLines("> meta data modified:",
                indent("\n".join(meta), '   ')))

    def _status(self, workspacePath):
        status = ScmStatus()
        try:
            output = self.callSubversion(workspacePath, 'status')
            if output:
                self.__statusModified(workspacePath, status, output)

            output = self.callSubversion(workspacePath, 'info', '--xml')
            info = ElementTree.fromstring(output)
            entry = info.find('entry')
            url = entry.find('url').text
            revision = entry.attrib['revision']

            if self.__url != url:
                status.add(ScmTaint.switched,
                    "> URL: configured: '{}', actual: '{}'".format(self.__url, url))
            if self.__revision is not None and int(revision) != int(self.__revision):
                status.add(ScmTaint.switched,
                    "> revision: configured: {}, actual: {}".format(self.__revision, revision))

        except BuildError as e:
            status.add(ScmTaint.error, e.slogan)

        return status

    def _getAuditSpec(self):
        return ("svn", self.__dir, {})


class SvnAudit(ScmAudit):

    METADATA_IGNORES = ([], ['.svn'])

    SCHEMA = schema.Schema({
        'type' : 'svn',
        'dir' : str,
        'url' : str,
        'revision' : int,
        'dirty' : bool,
        'repository' : {
            'root' : str,
            'uuid' : str
        },
        schema.Optional('patches') : AUDIT_PATCHES_SCHEMA,
        schema.Optional('modified') : bool,
    })

    async def _scanDir(self, workspace, dir, extra):
        self.__dir = dir
        try:
            info = ElementTree.fromstring(await check_output(
                ["svn", "info", "--xml", dir],
                cwd=workspace, universal_newlines=True, errors='replace'))
            self.__url = info.find('entry/url').text
            self.__revision = int(info.find('entry').get('revision'))
            self.__repoRoot = info.find('entry/repository/root').text
            self.__repoUuid = info.find('entry/repository/uuid').text

            status = await check_output(["svn", "status", dir],
                cwd=workspace, universal_newlines=True, errors='replace')
            self.__dirty = status != ""
        except subprocess.CalledProcessError as e:
            raise BuildError("Svn audit failed: " + str(e))
        except OSError as e:
            raise BuildError("Error calling svn: " + str(e))
        except ElementTree.ParseError as e:
            raise BuildError("Invalid XML received from svn")

    def _load(self, data):
        self.__dir = data["dir"]
        self.__url = data["url"]
        self.__revision = data["revision"]
        self.__dirty = data["dirty"]
        self.__repoRoot = data["repository"]["root"]
        self.__repoUuid = data["repository"]["uuid"]
        self._modified = data.get("modified")

    async def _scanModified(self, workspace, dir):
        if not self.__dirty:
            return (False, False)
        try:
            files, meta = classifySvnStatus(await check_output(
                ["svn", "status", "--xml", dir],
                cwd=workspace, universal_newlines=True, errors='replace'))
        except subprocess.CalledProcessError as e:
            raise BuildError("Svn audit failed: " + str(e))
        except OSError as e:
            raise BuildError("Error calling svn: " + str(e))
        except ElementTree.ParseError as e:
            raise BuildError("Invalid XML received from svn")
        return (files, bool(meta))

    def dump(self):
        ret = {
            "type" : "svn",
            "dir" : self.__dir,
            "url" : self.__url,
            "revision" : self.__revision,
            "dirty" :  self.__dirty,
            "repository" : {
                "root" :  self.__repoRoot,
                "uuid" :  self.__repoUuid,
            }
        }
        if self._modified is not None:
            ret["modified"] = self._modified
        return ret

    def getStatusLine(self):
        return self.__url + "@" + str(self.__revision) + ("-dirty" if self.__dirty else "")
