# Bob build tool
# Copyright (C) 2017  Jan Klötzke
#
# SPDX-License-Identifier: GPL-3.0-or-later

from ..errors import BuildError, ParseError
from ..stringparser import IfExpression
from ..utils import joinLines
from .patch import PatchOverlay, forgetPatches, getPatchStatus, isPatchedStateUnchanged, \
    makePatchPathsAbsolute, overlayFingerprint, removePatches, substitutePatches
from abc import ABCMeta, abstractmethod
import asyncio
from enum import Enum
from shlex import quote
import fnmatch
import os
import re

SYNTHETIC_SCM_PROPS = frozenset(('__source', 'recipe', 'overridden'))

def nestedScmPaths(directory, scmDirs):
    """Return the SCM directories below a directory, relative to it.

    The ``scmDirs`` are the directories of all SCMs of a workspace. The
    directory itself and SCMs that are not below it are not returned.
    """
    directory = os.path.normpath(directory)
    prefix = "" if directory == "." else directory + os.sep
    ret = []
    for d in scmDirs:
        d = os.path.normpath(d)
        if d != directory and d != "." and d.startswith(prefix):
            ret.append(d[len(prefix):])
    return ret

def _freezeValue(value):
    """Recursively turn a (possibly nested) value into a hashable one.

    scmOverrides 'match' and 'set' allow arbitrary values (e.g. the 'headers'
    dict of an url SCM). Such nested dicts/lists are unhashable, so convert
    them into frozensets/tuples to make ScmOverride hashable.
    """
    if isinstance(value, dict):
        return frozenset((k, _freezeValue(v)) for k, v in value.items())
    if isinstance(value, list):
        return tuple(_freezeValue(v) for v in value)
    return value

def _encodeValue(value):
    """Recursively make a value of an override json-serializable.

    The values of 'match', 'set' and 'append' are taken verbatim from the
    configuration. They may hold IfExpression objects anywhere. These are
    encoded as ``{ "!expr" : "..." }``. To keep the encoding unambiguous, all
    dictionary keys that start with "!" are escaped by another "!".
    """
    if isinstance(value, IfExpression):
        return { '!expr' : str(value) }
    elif isinstance(value, dict):
        return { (("!" + k) if isinstance(k, str) and k.startswith("!") else k)
                    : _encodeValue(v)
                 for k, v in value.items() }
    elif isinstance(value, list):
        return [ _encodeValue(v) for v in value ]
    return value

def _decodeValue(value):
    """Reverse _encodeValue()."""
    if isinstance(value, dict):
        if value.keys() == { '!expr' }:
            return IfExpression(value['!expr'])
        return { (k[1:] if isinstance(k, str) and k.startswith("!") else k)
                    : _decodeValue(v)
                 for k, v in value.items() }
    elif isinstance(value, list):
        return [ _decodeValue(v) for v in value ]
    return value

class ScmOverride:
    # Internal key of an override. Relative patch file names are taken
    # relative to this directory. Set for overrides from user config files.
    PATCH_DIR = "__patchDir"

    def __init__(self, override):
        self.__match = override.get("match", {})
        self.__del = override.get("del", [])
        self.__set = override.get("set", {})
        self.__if = override.get("if", None)
        self.__replace = override.get("replace", {})
        self.__append = override.get("append", {})
        self.__patchDir = override.get(self.PATCH_DIR)

    def __getstate__(self):
        # We don't persis the if-condition because it has already been
        # evaluated after the initial SCM instance was created. It's also not
        # json-serializable becuase of the IfExpression object. Other values
        # may hold IfExpression objects too (e.g. conditions of patches). They
        # are kept but must be encoded for the same reason.
        return (_encodeValue(self.__match), self.__del,
                _encodeValue(self.__set), self.__replace,
                _encodeValue(self.__append), self.__patchDir)

    def __setstate__(self, s):
        (match, self.__del, set, self.__replace, append, self.__patchDir) = s
        self.__match = _decodeValue(match)
        self.__set = _decodeValue(set)
        self.__append = _decodeValue(append)
        self.__if = None

    def __doesMatch(self, scm, env):
        if self.__if is not None and not env.evaluate(self.__if, "scmOverride::if"): return False
        for (key, value) in self.__match.items():
            if key not in scm: return False
            if type(scm[key]) != type(value): return False
            if isinstance(value, str):
                value = env.substitute(value, "scmOverride::match")
                if not fnmatch.fnmatchcase(scm[key], value): return False
            else:
                if scm[key] != value: return False
        return True

    def __hash__(self):
        return hash((_freezeValue(self.__match), frozenset(self.__del),
            _freezeValue(self.__set), _freezeValue(self.__replace),
            _freezeValue(self.__append), self.__patchDir))

    def __eq__(self, other):
        return ((self.__match, self.__del, self.__set, self.__replace,
                 self.__append, self.__patchDir) ==
            (other.__match, other.__del, other.__set, other.__replace,
             other.__append, other.__patchDir))

    def __substValue(self, env, action, key, value):
        """Substitute a value of the 'set' or 'append' action."""
        prop = "scmOverrides::{}: {}".format(action, key)
        if key == "patches":
            # Substitute first. A variable might hold an absolute path.
            value = substitutePatches(value, lambda p: env.substitute(p, prop))
            if self.__patchDir is not None:
                value = makePatchPathsAbsolute(value, self.__patchDir)
        elif isinstance(value, str):
            value = env.substitute(value, prop)
        return value

    def __applyEnv(self, env):
        rm = [ env.substitute(d, "scmOverrides::del") for d in self.__del ]
        set = { k : self.__substValue(env, "set", k, v)
                for (k,v) in self.__set.items() }
        append = { k : self.__substValue(env, "append", k, v)
                   for (k,v) in self.__append.items() }
        replace = {}
        for (key, subst) in self.__replace.items():
            pattern = subst["pattern"]
            replacement = subst["replacement"]
            if subst.get("substituteReplace", False):
                pattern = env.substitute(pattern, "scmOverrides::replace: "+key+": pattern")
                replacement = env.substitute(replacement, "scmOverrides::replace: "+key+": replacement")
            try:
                replace[key] = (re.compile(pattern), replacement)
            except re.error as e:
                raise ParseError("Invalid scmOverrides replace pattern: '{}': {}"
                    .format(e.pattern, str(e)))
        return rm, set, replace, append

    def mangle(self, scm, env):
        ret = False
        if self.__doesMatch(scm, env):
            rm, set, replace, append = self.__applyEnv(env)

            ret = True
            scm = scm.copy()
            for d in rm:
                if d in scm: del scm[d]
            scm.update(set)
            for (key, (pat, repl)) in replace.items():
                if key in scm:
                    scm[key] = pat.sub(repl, scm[key])
            for (key, values) in append.items():
                if key not in scm:
                    scm[key] = list(values)
                elif isinstance(scm[key], list):
                    scm[key] = scm[key] + values
                else:
                    raise ParseError("scmOverrides: cannot append to '{}': not a list ({})"
                                        .format(key, type(scm[key]).__name__))
        return ret, scm

    def __str__(self):
        import yaml
        class Dumper(yaml.SafeDumper):
            pass
        Dumper.add_representer(IfExpression,
            lambda dumper, cond: dumper.represent_scalar('!expr', str(cond)))
        spec = {}
        if self.__match: spec['match'] = self.__match
        if self.__del: spec['del'] = self.__del
        if self.__set: spec['set'] = self.__set
        if self.__replace: spec['replace'] = self.__replace
        if self.__append: spec['append'] = self.__append
        return yaml.dump(spec, Dumper=Dumper, default_flow_style=False).rstrip()


class ScmTaint(Enum):
    """
    The taint flags are single letter flags that indicate certain states of the
    SCM.

    Their meaning is as follows:
     - attic - Recipe changed. Will be moved to attic.
     - collides - New checkout but obstructed by existing file.
     - error - Something went really wrong when getting status.
     - modified -  Files of the SCM have been modified wrt. checked out commit.
     - modified_meta - The meta data of the SCM has been modified, e.g. staged
       changes, properties or scheduled additions and removals. This is not
       necessarily visible in the files.
     - new - New checkout.
     - overridden - A scmOverrides entry applies.
     - switched - The SCM branch/tag/commit was changed by the user.
     - unknown - Not enough information to get further status.
     - unpushed_main - Configured branch with commits not in remote.
     - unpushed_local - Some local branch with unpushed commits exists.
    """
    attic = 'A'
    collides = 'C'
    error = 'E'
    modified = 'M'
    modified_meta = 'I'
    new = 'N'
    overridden = 'O'
    patched = 'P'
    switched = 'S'
    unknown = '?'
    unpushed_main = 'U'
    unpushed_local = 'u'

class ScmStatus:
    """"
    Describes an SCM status wrt. recipe.

    The important status is stored as a set of ScmTaint flags. Additionally the
    'description' field holds any output from the SCM tool that is interesting
    to the user to judge the SCM status. This is only shown in verbose output
    mode.
    """

    def __init__(self, flag=None, description=""):
        self.__flags = {}
        if flag is not None:
            self.__flags[flag] = description

    def __str__(self):
        return "".join(sorted(f.value for f in self.flags))

    @property
    def clean(self):
        """
        Is SCM branch/tag/commit the same as specified in the recipe and no
        local changes?
        """
        return not self.dirty

    @property
    def dirty(self):
        """
        Is SCM is dirty?

        Could be: errors, modified files or meta data or switched to another
        branch/tag/commit/repo.  Unpushed commits on the configured branch also
        count as dirty because they are locally commited changes that are not
        visible upstream. On the other hand unpushed changes on unrelated
        branches (unpushed_local) do not count.
        """
        return bool(self.flags & {ScmTaint.modified, ScmTaint.modified_meta,
            ScmTaint.error, ScmTaint.switched, ScmTaint.unpushed_main})

    @property
    def error(self):
        """
        Check if SCM is in an error state.

        Set if the SCM command returned a error code or something unexpected
        happened while gathering the status.
        """
        return ScmTaint.error in self.flags

    @property
    def expendable(self):
        """
        Could the SCM be deleted without loosing user data?

        This is more strict than 'dirty' because it includes unrelated local
        branches that the user might have created.
        """
        return not self.dirty and self.flags.isdisjoint(
            {ScmTaint.unpushed_local, ScmTaint.unknown})

    @property
    def flags(self):
        return frozenset(self.__flags.keys())

    def description(self, subset=None):
        if subset:
            flags = {
                flag : description for flag,description in self.__flags.items()
                if flag in subset
            }
        else:
            flags = self.__flags

        # join active descriptions sorted by flag value
        return joinLines(*(d for f,d in
            sorted(flags.items(), key=lambda x: x[0].value)))

    def add(self, flag, description=""):
        if flag in self.__flags:
            self.__flags[flag] = joinLines(self.__flags[flag], description)
        else:
            self.__flags[flag] = description

    def remove(self, flag):
        self.__flags.pop(flag, None)

    def merge(self, other):
        for flag,description in other.__flags.items():
            self.add(flag, description)


class Scm(metaclass=ABCMeta):
    """Represents a single SCM of a checkout step.

    Each entry of the ``checkoutSCM`` section of a recipe is represented by
    an object of a subclass of this class, depending on the ``scm`` type
    (e.g. ``git`` or ``url``). The SCMs of a checkout step are retrieved
    with :meth:`bob.input.Step.getScmList`. All SCM objects are
    read-only.

    Only the documented methods are part of the stable plugin API. All other
    methods are internal and might change without notice.
    """

    def __init__(self, spec, overrides):
        # Recipe foobar, checkoutSCM dir:., url:asdf
        self.__source = spec.get("__source", "<unknown>") + " in checkoutSCM: dir:" + \
            spec.get("dir", ".") + ", url:" + spec.get("url", "?")
        self.__recipe = spec["recipe"]
        self.__overrides = overrides
        self.__patches = PatchOverlay(spec) if spec.get("patches") else None

    def _diffSpec(self, oldScm):
        oldSpec = oldScm.getProperties(False)
        newSpec = self.getProperties(False)
        ret = set()
        for k in sorted(set(oldSpec.keys()) | set(newSpec.keys())):
            if oldSpec.get(k) != newSpec.get(k):
                ret.add(k)

        ret -= SYNTHETIC_SCM_PROPS
        ret -= {"if"}
        # Patches are handled by switch() of the base class
        ret -= {"patches"}
        return ret

    def _getRecipe(self):
        return self.__recipe

    def getSource(self):
        return self.__source

    def getProperties(self, isJenkins, pretty=False):
        """Return the properties of the SCM as dictionary.

        The returned dictionary describes the SCM with its fully substituted
        values. It holds the keys that are documented for the respective SCM
        type in the :ref:`configuration-recipes-scm` section, e.g. ``scm``,
        ``dir`` and ``url``, plus some type specific keys. Additionally the
        following keys are always present:

        * ``recipe``: Path of the recipe or class file that declared the SCM.
        * ``overridden``: True if at least one
          :ref:`configuration-config-scmOverrides` entry was applied to the
          SCM, False otherwise.

        Keys that start with a double underscore (``__``) are internal and
        must not be relied upon.

        :param isJenkins: Pass True if the properties are used for a Jenkins
            build. Plugins should always pass False.
        :type isJenkins: bool
        :param pretty: If True, the properties are meant for human
            consumption. Internal properties are omitted and some SCMs leave
            out properties that are unset or have their default value. Some
            values may be formatted differently too (e.g. file modes).
        :type pretty: bool
        :return: Dictionary of SCM properties
        :rtype: dict[str, Any]
        """
        # XXX: keep in sync with SYNTHETIC_SCM_PROPS
        ret = {
            "recipe" : self.__recipe,
            "overridden" : bool(self.__overrides),
        }
        if not pretty:
            ret["__source"] = self.__source
        if self.__patches is not None:
            ret["patches"] = self.__patches.getProperties(pretty)
        return ret

    async def invoke(self, invoker, workspaceCreated, scmDirs=()):
        """Execute the SCM checkout with the passed invoker instance.

        Runs the actual SCM (see :meth:`_invoke`) and applies the patches
        afterwards, if any. The ``scmDirs`` are the directories of all SCMs
        of the workspace. Nested SCMs are excluded from the fingerprint of
        the patched directory (see :meth:`status`).
        """
        # The SCM calls _prepareUpdate() before it modifies an existing
        # checkout. If it does not touch the workspace, the patches stay. A
        # fresh checkout has no patches applied. Normally, postAttic() was
        # called already but the directory might have been removed by other
        # means.
        workspace = invoker.joinPath()
        fresh = workspaceCreated or not os.path.isdir(invoker.joinPath(self.getDirectory()))
        if fresh:
            forgetPatches(workspace, self.getDirectory())
        await self._invoke(invoker, workspaceCreated)
        if self.__patches is None:
            return

        # The patched directory is only considered unmodified later if the
        # sources were pristine before the patches were applied.
        loop = asyncio.get_running_loop()
        async def isPristine():
            if fresh: return True
            status = await loop.run_in_executor(None, self._status, workspace)
            return status.flags.isdisjoint({ScmTaint.modified,
                ScmTaint.modified_meta, ScmTaint.error})
        async def fingerprint():
            return await loop.run_in_executor(None, self.__patchFingerprint,
                                              workspace, scmDirs)
        await self.__patches.apply(invoker, self.getDirectory(), isPristine,
                                   fingerprint)

    def __patchFingerprint(self, workspacePath, scmDirs):
        ignoreDirs, ignorePaths = self._getMetadataIgnores()
        return overlayFingerprint(workspacePath, self.getDirectory(), ignoreDirs,
            list(ignorePaths) + nestedScmPaths(self.getDirectory(), scmDirs))

    def _getMetadataIgnores(self):
        """Return the meta data of the SCM in its directory.

        Returns a tuple of directory names that are ignored anywhere and of
        paths relative to the SCM directory. They are excluded from the
        fingerprint of patched directories. Nothing else is ignored.
        """
        return ([], [])


    @abstractmethod
    async def _invoke(self, invoker, workspaceCreated):
        """Execute the SCM checkout with the passed invoker instance.

        Everything must be done with the passed invoker instance. It will be
        configured for the right workspace and will do the logging, error
        handling and so on...

        The implementation must call :meth:`_prepareUpdate` before it
        modifies an existing checkout.
        """

    async def _prepareUpdate(self, invoker):
        """Announce that an existing checkout is about to be modified.

        SCM implementations must call this in _invoke() and _switch() before
        they change files of an existing checkout. This removes the patches
        so that the SCM operates on pristine sources. The patches are applied
        again after the SCM finished. Calling it more than once, or when the
        workspace is not modified in the end, is harmless.
        """
        await removePatches(invoker, self.getDirectory())

    def canSwitch(self, oldScm):
        """Determine if an inline switch of a checkout from oldScm is
        possible.

        The judgement is done by :meth:`_canSwitch`. Changes of the patches
        are always possible.
        """
        return self._canSwitch(oldScm)

    def _canSwitch(self, oldScm):
        """Determine if an inline switch of a checkout from oldScm is
        possible.

        The judgement is purely done on the specification of this SCM and
        oldScm. If the SCM supports a switch from oldScm then this method
        may return True. It must return False in any other case. In case it
        returns True the Scm.switch() method will be invoked to do the acutal
        switch in the workspace. This might still fail if the workspace is in
        an unexpected state. Changes of the patches need not be considered.
        """
        return False

    async def switch(self, invoker, oldScm):
        """Try to switch the checkout in the workspace from oldScm.

        Removes the applied patches and lets the SCM do the actual switch
        (see :meth:`_switch`). The patches of this SCM are applied by the
        following :meth:`invoke`. If the patches cannot be removed, the switch
        fails and the checkout is moved to the attic.
        """
        try:
            await self._prepareUpdate(invoker)
        except BuildError as e:
            invoker.fail("Cannot switch:", e.slogan)
        return await self._switch(invoker, oldScm)

    async def _switch(self, invoker, oldScm):
        """Try to switch the checkout in the workspace from oldScm.

        If the switch succeeds then the checkout won't be moved to the attic.
        The SCM has to make sure that the result is the same as if the SCM was
        moved to the attic and a fresh checkout would have been done.
        """
        return False

    def asDigestScript(self):
        """Return forward compatible stable string describing this SCM.

        See :meth:`_asDigestScript`. The patches are part of the description.
        """
        ret = self._asDigestScript()
        if self.__patches is not None:
            ret += self.__patches.asDigestScript()
        return ret

    @abstractmethod
    def _asDigestScript(self):
        """Return forward compatible stable string describing this SCM.

        The string should represent what the SCM checks out. This is different
        from the actual actions that are returned by asScript() or asJenkins()
        which might evolve in future versions. The returned string is used to
        compute the various IDs and to detect changes to the SDM.
        """
        return ""

    def asJenkins(self, workPath, config):
        """Return Jenkins xml.etree.ElementTree fragment that does the checkout.

        This is only called if hasJenkinsPlugin() returns True. In this case
        asScript() is not used on Jenkins.
        """
        return None

    def hasJenkinsPlugin(self):
        """Does this SCM use a Jenkins plugin?

        SCMs with patches never use a plugin. The plugins do not know about
        the patches and cannot remove them before updating a workspace.
        """
        return self.__patches is None and self._hasJenkinsPlugin()

    def _hasJenkinsPlugin(self):
        """Does this SCM have a Jenkins plugin?"""
        return False

    @abstractmethod
    def getDirectory(self):
        """Return relative directory that this SCM owns in the workspace.

        :return: Directory of the SCM, relative to the workspace of the
            checkout step. This is the ``dir`` property of the SCM.
        :rtype: str
        """
        return ""

    @abstractmethod
    def isDeterministic(self):
        """Return whether the SCM is deterministic.

        A SCM is deterministic if it always checks out the same content, e.g.
        a git commit or tag but not a branch.

        :return: True if the SCM is deterministic, otherwise False.
        :rtype: bool
        """
        return False

    def isLocal(self):
        """Return whether the SCM does not use any remote repository.

        Such SCMs (e.g. ``import``) are treated specially because there is
        no notion of checkout/checkin.

        :return: True if the SCM is local, otherwise False.
        :rtype: bool
        """
        return False

    def status(self, workspacePath, scmDirs=()):
        """Get SCM work-space status.

        See :meth:`_status`. The applied patches are not considered as
        modification if the sources were unmodified before they were applied
        and nothing changed since then. Modifications of the SCM meta data
        (:attr:`ScmTaint.modified_meta`) cannot be caused by patches. They
        always keep the ``modified`` flag. The ``scmDirs`` are the directories
        of all SCMs of the workspace. Changes in nested SCMs are not
        considered.
        """
        status = self._status(workspacePath)
        patched = getPatchStatus(workspacePath, self.getDirectory())
        if patched == "unknown":
            status.add(ScmTaint.error, '> unknown state of patches')
        elif patched == "applied" and ScmTaint.modified in status.flags and \
             ScmTaint.modified_meta not in status.flags and \
             self.__isPatchedStateUnchanged(workspacePath, scmDirs):
            status.remove(ScmTaint.modified)
        if self.__patches is not None:
            status.add(ScmTaint.patched)
        return status

    def __isPatchedStateUnchanged(self, workspacePath, scmDirs):
        ignoreDirs, ignorePaths = self._getMetadataIgnores()
        return isPatchedStateUnchanged(workspacePath, self.getDirectory(), ignoreDirs,
            list(ignorePaths) + nestedScmPaths(self.getDirectory(), scmDirs))

    def _status(self, workspacePath):
        """Get SCM work-space status.

        The purpose of this method is to return the status of the given
        directory in the work-space. The returned value is used for 'bob
        status' and to implement --clean-checkout. Shall return a ScmStatus()
        object.

        This method is called when building with --clean-checkout. If the
        returned ScmStatus objects 'error' or 'dirty' properties are True then
        the SCM is moved to the attic, while clean directories are not.

        Modifications of files must be reported as ``modified``.
        Modifications of the meta data of the SCM, that are not necessarily
        visible in the files, must be reported as ``modified_meta``. Only the
        former can be caused by patches and are thus hidden if the patches
        were applied cleanly (see :meth:`status`).
        """

        return ScmStatus()

    def getActiveOverrides(self):
        """Return list of ScmOverride objects that matched this SCM."""
        return self.__overrides

    def getAuditSpec(self):
        """Return spec for audit trail generation.

        See :meth:`_getAuditSpec`. The patches are added to the extra meta
        information.
        """
        spec = self._getAuditSpec()
        if spec is None or self.__patches is None:
            return spec
        typ, directory, extra = spec
        extra = extra.copy()
        extra['patches'] = self.__patches.getManifest()
        return typ, directory, extra

    def _getAuditSpec(self):
        """Return spec for audit trail generation.

        Must return a tuple of three elements. The first element is a string that
        is used to find the right Audit class (see bob.audit.Artifact.SCMS).
        The second element is a relative directory in the workspace that must
        be audited. The third element is a dict with additional meta information
        that is passed to the audit scanner.

        If the SCM does not support audit trail generation then None shall be
        returned.
        """
        return None

    def hasLiveBuildId(self):
        """Check if live build-ids are supported."""
        return False

    async def predictLiveBuildId(self, step):
        """Query server to predict live build-id."""
        return None

    def calcLiveBuildId(self, workspacePath):
        """Calculate live build-id from workspace."""
        return None

    def postAttic(self, workspace):
        """Called after the SCM directory was moved to the attic.

        Nested directories are moved too. Their patches are forgotten.
        """
        forgetPatches(workspace, self.getDirectory())


class ScmAudit(metaclass=ABCMeta):
    # Meta data of the SCM in its directory: names of directories anywhere and
    # paths relative to the directory. See Scm._getMetadataIgnores().
    METADATA_IGNORES = ([], [])

    # Concluded modification state. None if unknown.
    _modified = None

    @classmethod
    async def fromDir(cls, workspace, dir, extra, scmDirs=()):
        """Create SCM audit record by scanning a directory.

        Concludes if the sources were modified by the user, if the SCM can
        detect modifications (see :meth:`_scanModified`). Like :meth:`Scm.status`,
        cleanly applied patches are not considered as modification. An
        unknown state of the patches is a modification. The ``scmDirs`` are
        the directories of all SCMs of the workspace. Changes in nested SCMs
        are not considered.
        """
        scm = cls()
        await scm._scanDir(workspace, dir, extra)
        modified = await scm._scanModified(workspace, dir)
        if modified is not None:
            files, meta = modified
            if extra.get('patches'):
                if getPatchStatus(workspace, dir) == "unknown":
                    files = True
                elif files and not meta:
                    ignoreDirs, ignorePaths = cls.METADATA_IGNORES
                    ignorePaths = list(ignorePaths) + nestedScmPaths(dir, scmDirs)
                    files = not await asyncio.get_running_loop().run_in_executor(
                        None, isPatchedStateUnchanged, workspace, dir, ignoreDirs,
                        ignorePaths)
            scm._modified = files or meta
        return scm

    @classmethod
    def fromData(cls, data):
        """Restore SCM audit from serialized record"""
        scm = cls()
        scm._load(data)
        return scm

    @abstractmethod
    async def _scanDir(self, workspace, dir):
        """Scan directory for SCM"""
        pass

    async def _scanModified(self, workspace, dir):
        """Scan directory for modifications.

        Called after :meth:`_scanDir`. Must return a tuple of two bools that
        tell if files or meta data of the SCM (e.g. staged changes) were
        modified. Like ``modified`` and ``modified_meta`` of
        :meth:`Scm._status`. Returns None if the SCM cannot detect
        modifications.
        """
        return None

    @abstractmethod
    def _load(self, data):
        """Load from persisted record"""
        pass

    @abstractmethod
    def dump(self):
        """Serialize state into an ElementTree.Element"""
        pass

    def getStatusLine(self):
        return "unknown"
