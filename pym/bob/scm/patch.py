# Bob build tool
# SPDX-License-Identifier: GPL-3.0-or-later

"""A transport-independent, recipe-local unified-diff overlay.

Patches are applied with GNU patch. Bob only adds what GNU patch cannot know
about: the patch content is part of the checkout identity and a failed stack
is rolled back.

Which patches are applied to the directories of a workspace is recorded in a
state file next to the workspace. This allows to remove them before the SCM
updates the checkout, regardless of the current recipe.
"""

from ..errors import BobError, BuildError, ParseError
from ..stringparser import IfExpression
from ..utils import hashDirectory
import base64
import hashlib
import json
import os
import schema
import tempfile


# Changing this means the checkout identity changes too. It describes how the
# patches are applied, i.e. the GNU patch options below. Touching this must be
# guarded by a policy to keep backwards compatibility.
_PATCH_FORMAT_VERSION = 'gnu-patch-v1'

# Unified diffs (including git extended headers) only. Hunks must apply
# without fuzz but may be found at an offset. Never ask questions, never
# reverse a patch on our own and never leave backup or reject files behind.
# The --binary option disables the line ending conversions of GNU patch, so
# that patches are applied and reversed byte-exactly on all platforms.
_PATCH_COMMAND = ['patch', '--batch', '--forward', '--unified', '--fuzz=0',
                  '--binary', '--no-backup-if-mismatch', '--reject-file=-',
                  '--get=0']
# Make sure the messages of GNU patch are not localized.
_PATCH_ENV = {'LC_ALL': 'C'}

# A plain string is a shortcut for a single 'file' with default 'strip'.
PATCHES_SCHEMA = schema.Schema([schema.Or(str, schema.Schema({
    schema.Or('file', 'files', 'series') : str,
    schema.Optional('strip') : int,
    schema.Optional('if') : schema.Or(str, IfExpression),
}))])

# The patches as recorded in the audit trail. See getManifest().
AUDIT_PATCHES_SCHEMA = [schema.Schema({
    'path' : str,
    'strip' : int,
    'digestSHA1' : str,
    'data' : str,
})]


# Directory next to the workspace that holds the hash caches of the patched
# directories.
_CACHE_DIR = 'patches-cache'


def _fingerprintCache(workspace, directory):
    """Path of the hash cache of a patched directory.

    The cache stores the file digests by their path relative to the hashed
    directory. Every patched directory thus needs a cache of its own.
    """
    name = hashlib.sha1(os.fsencode(os.path.normpath(directory))).hexdigest()
    return os.path.join(workspace, os.pardir, _CACHE_DIR, name + '.bin')


def overlayFingerprint(workspace, directory, ignoreDirs, ignorePaths):
    """Fingerprint of a patched directory in a workspace.

    Shared by the overlay state and status. Nothing but the passed
    ``ignoreDirs`` (names, anywhere) and ``ignorePaths`` (relative to the
    directory) are ignored. The caller passes the SCM meta data and the
    directories of nested SCMs. A hash cache next to the workspace prevents
    rehashing unchanged files, which matters for big source trees.
    """
    cache = _fingerprintCache(workspace, directory)
    try:
        os.makedirs(os.path.dirname(cache), exist_ok=True)
    except OSError:
        cache = None # still works, just slower
    return hashDirectory(os.path.join(workspace, directory), cache,
                         ignoreDirs=list(ignoreDirs), ignorePaths=ignorePaths).hex()


class _PartialPatchError(BuildError):
    """GNU patch failed after a successful dry-run.

    The directory might have been modified partially. Its state is unknown.
    """
    pass


class _Patch:
    """One resolved patch and the metadata needed to replay it safely."""

    def __init__(self, name, strip, digest, data):
        self.name = name
        self.strip = strip
        self.digest = digest
        self.data = data

    @classmethod
    def fromData(cls, name, strip, data):
        if not isinstance(strip, int) or isinstance(strip, bool) or strip < 0:
            raise ParseError("Invalid patch strip level: '{}'".format(strip))
        return cls(name, strip, hashlib.sha1(data).hexdigest(), data)

    @classmethod
    def fromProperty(cls, spec):
        """Restore a patch that was resolved by resolvePatches()."""
        name = spec.get('file')
        data = spec.get('__data')
        if name is None or data is None:
            raise ParseError("Unresolved patch: '{}'".format(name))
        try:
            data = base64.b64decode(data, validate=True)
        except (TypeError, ValueError) as e:
            raise ParseError("Invalid persisted patch '{}': {}".format(name, e))
        ret = cls.fromData(name, spec.get('strip', 1), data)
        if ret.digest != spec.get('digestSHA1', ret.digest):
            raise ParseError("Persisted patch digest does not match '{}'".format(name))
        return ret

    def asProperty(self):
        return {'file': self.name, 'strip': self.strip,
                'digestSHA1': self.digest,
                '__data': base64.b64encode(self.data).decode('ascii')}

    def asManifestEntry(self):
        return {'path': self.name, 'strip': self.strip,
                'digestSHA1': self.digest,
                'data': base64.b64encode(self.data).decode('ascii')}

    async def run(self, invoker, directory, reverse=False):
        """Apply (or reverse) the patch with GNU patch.

        A dry-run is done first. Only if the whole patch applies, the checkout
        is actually modified. Hence, the checkout is left unchanged if this
        method fails. Should the patch fail anyway (e.g. because a file cannot
        be written), :class:`_PartialPatchError` is raised. The checkout might
        be modified partially then.
        """
        # The persisted patch might not exist as file (e.g. on Jenkins).
        # Always use the bytes that are part of the checkout identity.
        fd, patchFile = tempfile.mkstemp(prefix='bob-', suffix='.patch')
        try:
            with os.fdopen(fd, 'wb') as f:
                f.write(self.data)
            args = _PATCH_COMMAND + ['--strip={}'.format(self.strip),
                                     '--input=' + patchFile]
            if reverse:
                args.append('--reverse')
            action = "reverse" if reverse else "apply"

            ret = await self.__patch(invoker, directory, args + ['--dry-run'])
            if ret.returncode != 0:
                raise BuildError("Cannot {} patch '{}'".format(action, self.name),
                                 help=(ret.stdout + ret.stderr).rstrip())

            ret = await self.__patch(invoker, directory, args)
            if ret.returncode != 0:
                raise _PartialPatchError("Failed to {} patch '{}' after successful dry-run"
                                    .format(action, self.name),
                                 help=(ret.stdout + ret.stderr).rstrip())
            for line in ret.stdout.splitlines():
                if line.startswith('Hunk #'):
                    invoker.info("{}: {}".format(self.name, line))
        finally:
            os.unlink(patchFile)

    @staticmethod
    async def __patch(invoker, directory, args):
        return await invoker.runCommand(args, cwd=directory, stdout=True,
                                        stderr=True, env=_PATCH_ENV,
                                        specEnv=False)


def _resolvePaths(root, patches, loader):
    """Expand the 'patches' entries of a recipe into (name, entry) tuples.

    A plain string entry is a shortcut for a single 'file'.

    Relative paths are relative to the recipe directory (root). Absolute paths
    are taken as they are.
    """
    ret = []
    for patch in patches:
        if isinstance(patch, str):
            patch = { 'file' : patch }
        if 'file' in patch:
            files = [patch['file']]
        elif 'files' in patch:
            pattern = patch['files']
            if '**' in pattern:
                raise ParseError("Recursive patch glob is not supported: '{}'".format(pattern))
            files = loader.globFiles(os.path.join(root, pattern))
            if not os.path.isabs(pattern):
                files = [os.path.relpath(path, root) for path in files]
            if not files:
                raise ParseError("Patch glob '{}' did not match any files".format(pattern))
        elif 'series' in patch:
            series = os.path.join(root, patch['series'])
            try:
                lines = loader.loadBinary(series).decode('utf-8').splitlines()
            except (OSError, UnicodeDecodeError) as e:
                raise ParseError("Cannot read patch series '{}': {}".format(patch['series'], e))
            files = []
            for line in lines:
                line = line.strip()
                if not line or line.startswith('#'):
                    continue
                fields = line.split()
                if len(fields) != 1:
                    raise ParseError("Patch series '{}' has unsupported options"
                                     .format(patch['series']))
                files.append(fields[0])
            files = [os.path.join(os.path.dirname(patch['series']), f) for f in files]
        else:
            raise ParseError("Patch entry needs 'file', 'files', or 'series'")
        for name in files:
            ret.append((name, patch))
    return ret


def _mapPatchPaths(patches, fun):
    """Apply fun to all file names of a 'patches' list."""
    return [
        { k : (fun(v) if k in ('file', 'files', 'series') and isinstance(v, str)
               else v)
          for k, v in patch.items() }
        if isinstance(patch, dict) else
        fun(patch) if isinstance(patch, str) else patch
        for patch in patches
    ]


def substitutePatches(patches, env, prop):
    """Apply environment to a 'patches' list.

    Evaluate the 'if' condition of each patch, if present. For all remaining
    patches applies string substitution to the file names.
    """

    # Mind the scmOverrides! They have a very loose schema, so we must validate
    # here ourselves.
    try:
        patches = PATCHES_SCHEMA.validate(patches)
    except schema.SchemaError as e:
        raise ParseError(f"Error validating {prop}: {e}!")

    enabledPatches = []
    for patch in patches:
        if isinstance(patch, dict):
            # Preserve the condition for other checkout environments.
            patch = patch.copy()
            if not env.evaluate(patch.pop('if', None), prop + "::if"):
                continue
        enabledPatches.append(patch)

    return _mapPatchPaths(enabledPatches, lambda path: env.substitute(path, prop))


def makePatchPathsAbsolute(patches, baseDir):
    """Make the relative file names of a 'patches' list absolute.

    Used for the patches of scmOverrides. Their file names are relative to
    the config file instead of the recipe.
    """
    baseDir = os.path.abspath(baseDir)
    return _mapPatchPaths(patches, lambda path: os.path.join(baseDir, path))


def resolvePatches(recipe, patches, loader):
    """Resolve the 'patches' of an SCM into self-contained entries.

    Relative patch file names are looked up relative to the recipe that
    declared the SCM. All file system accesses are done through the loader, which must
    provide a ``loadBinary(path)`` and a ``globFiles(pattern)`` method. This
    allows the caller to track the files that the result depends on.

    The returned entries hold the patch contents. They are used as
    ``patches`` property of the SCM.
    """
    root = os.path.dirname(recipe)
    ret = []
    for name, entry in _resolvePaths(root, patches, loader):
        try:
            data = loader.loadBinary(os.path.join(root, name))
        except OSError as e:
            raise ParseError("Cannot read patch '{}': {}".format(name, e))
        ret.append(_Patch.fromData(name, entry.get('strip', 1), data).asProperty())
    return ret


class _PatchState:
    """Records which patches are applied to the directories of a workspace.

    The state is kept in a file next to the workspace. Each SCM directory that
    has patches applied has an entry. It records the applied patches (including
    their content) and the fingerprint of the patched directory.  The
    fingerprint is None if the directory was modified before the patches were
    applied. The hash caches that speed up the fingerprint are kept next to the
    state file (see :func:`overlayFingerprint`).

    While patches are applied or removed, the entry is marked as unknown. It
    stays like that if the operation was interrupted, a patch failed after
    its dry-run or the operation could not be rolled back.
    """

    FILE_NAME = 'patches.json'

    def __init__(self, workspace):
        self.__workspace = workspace
        self.__path = os.path.join(workspace, os.pardir, self.FILE_NAME)
        try:
            with open(self.__path, encoding='utf-8') as f:
                self.__dirs = json.load(f)
        except FileNotFoundError:
            self.__dirs = {}
        except (OSError, ValueError) as e:
            raise BuildError("Cannot read patch state '{}': {}".format(self.__path, e))

    def get(self, directory):
        return self.__dirs.get(os.path.normpath(directory))

    def set(self, directory, entry):
        directory = os.path.normpath(directory)
        if entry is None:
            if directory not in self.__dirs:
                return
            del self.__dirs[directory]
        else:
            self.__dirs[directory] = entry
        self.__save()

    def forgetTree(self, directory):
        """Drop the entries of a directory and all directories below it.

        Their hash caches are removed too.
        """
        directory = os.path.normpath(directory)
        prefix = "" if directory == "." else directory + os.sep
        remove = [ d for d in self.__dirs if d == directory or d.startswith(prefix) ]
        if remove:
            for d in remove:
                del self.__dirs[d]
                try:
                    os.unlink(_fingerprintCache(self.__workspace, d))
                except OSError:
                    pass
            self.__save()

    def __save(self):
        try:
            if self.__dirs:
                tmp = self.__path + '.new'
                with open(tmp, 'w', encoding='utf-8') as f:
                    json.dump(self.__dirs, f, sort_keys=True)
                os.replace(tmp, self.__path)
            elif os.path.exists(self.__path):
                os.unlink(self.__path)
        except OSError as e:
            raise BuildError("Cannot save patch state '{}': {}".format(self.__path, e))

    @staticmethod
    def isUnknown(entry):
        return entry is not None and entry.get('unknown', False)

    @staticmethod
    def unknownError(directory):
        return BuildError("Unknown state of the patches in '{}'".format(directory),
            help="Applying or removing the patches was interrupted or failed. "
                 "Move the directory away or use --clean-checkout to get a "
                 "fresh checkout.")


_UNKNOWN = {'unknown': True}


async def _runStack(invoker, directory, patches, reverse=False):
    """Apply (or reverse) a list of patches as a whole.

    Every patch is applied completely or not at all. If one patch fails,
    the already processed patches of the list are rolled back. Returns
    the error (or None) and whether the rollback succeeded. If a patch
    failed after its dry-run, nothing is rolled back because the directory
    might have been modified partially by the failed patch.
    """
    done = []
    try:
        for patch in patches:
            await patch.run(invoker, directory, reverse)
            done.append(patch)
    except _PartialPatchError as e:
        return e, False
    except BobError as e:
        try:
            for patch in reversed(done):
                await patch.run(invoker, directory, not reverse)
            return e, True
        except BobError:
            return e, False
    return None, True


def forgetPatches(workspace, directory):
    """Forget the patches of a directory (and below) that was moved away.

    The directory is not checked or touched in any way. This must be called
    if the directory is replaced by a fresh checkout.
    """
    _PatchState(workspace).forgetTree(directory)


async def removePatches(invoker, directory):
    """Remove the patches that are applied to a directory.

    The recorded patches are reversed, regardless of what the SCM declares
    now. Does nothing if no patches are applied.
    """
    state = _PatchState(invoker.joinPath())
    entry = state.get(directory)
    if entry is None:
        return
    if _PatchState.isUnknown(entry):
        raise _PatchState.unknownError(directory)

    invoker.info("Removing patches from '{}' before update".format(directory))
    patches = [ _Patch.fromProperty(p) for p in reversed(entry['patches']) ]
    state.set(directory, _UNKNOWN)
    err, restored = await _runStack(invoker, directory, patches, reverse=True)
    if err is not None:
        state.set(directory, entry if restored else _UNKNOWN)
        raise BuildError("Cannot remove patches from '{}' before updating it: {}"
                            .format(directory, err.slogan),
                         help=err.help)
    state.set(directory, None)


def getPatchStatus(workspace, directory):
    """Return the state of the patches of a directory in a workspace.

    Returns None if no patches are applied, "applied" if they are and
    "unknown" if applying or removing them did not finish.
    """
    entry = _PatchState(workspace).get(directory)
    if entry is None:
        return None
    if _PatchState.isUnknown(entry):
        return "unknown"
    return "applied"


def getPatchFingerprint(workspace, directory):
    """Return the fingerprint recorded after the patches were applied.

    Returns None if no patches are applied, their state is unknown or the
    directory was already modified before the patches were applied.
    """
    entry = _PatchState(workspace).get(directory)
    if entry is None or _PatchState.isUnknown(entry):
        return None
    return entry.get('fingerprint')


def isPatchedStateUnchanged(workspace, directory, ignoreDirs, ignorePaths):
    """Check if the patched directory is unmodified.

    True if the patches were applied on pristine sources and the directory
    still matches the state after they were applied. See
    :func:`overlayFingerprint` for the ignored paths.
    """
    recorded = getPatchFingerprint(workspace, directory)
    return recorded is not None and \
        recorded == overlayFingerprint(workspace, directory, ignoreDirs, ignorePaths)


class PatchOverlay:
    """The patches of a single SCM.

    Owned by :class:`bob.scm.scm.Scm`. The SCM passes its directory. The
    patches must have been resolved by :func:`resolvePatches`.
    """

    def __init__(self, spec):
        self.__patches = [_Patch.fromProperty(patch) for patch in spec['patches']]

    def getProperties(self, pretty):
        ret = [patch.asProperty() for patch in self.__patches]
        if pretty:
            ret = [ { k : v for k, v in patch.items() if not k.startswith('__') }
                    for patch in ret ]
        return ret

    def asDigestScript(self):
        return ' patch-format {}'.format(_PATCH_FORMAT_VERSION) + ''.join(
            ' patch {} p{}'.format(patch.digest, patch.strip)
            for patch in self.__patches)

    def getManifest(self):
        """Return serializable manifest data for audit records.

        The list holds the patches in the order they are applied. Each entry
        includes the (base64 encoded) content of the patch. Together with the
        audit record of the SCM, this is enough to recreate the patched
        sources.
        """
        return [patch.asManifestEntry() for patch in self.__patches]

    async def apply(self, invoker, directory, isPristine, fingerprint):
        """Apply the patches unless they are applied already.

        Right before the patches are applied, the coroutine ``isPristine()``
        tells whether the SCM has unmodified sources. Only then the
        ``fingerprint()`` (a coroutine too) of the patched directory is
        recorded. Otherwise the directory stays modified
        until the patches are applied again on pristine sources.
        """
        state = _PatchState(invoker.joinPath())
        entry = state.get(directory)
        properties = [patch.asProperty() for patch in self.__patches]
        if entry is not None:
            if _PatchState.isUnknown(entry):
                raise _PatchState.unknownError(directory)
            if entry['patches'] == properties:
                return
            await removePatches(invoker, directory)
            state = _PatchState(invoker.joinPath())

        pristine = await isPristine()
        state.set(directory, _UNKNOWN)
        err, restored = await _runStack(invoker, directory, self.__patches)
        if err is not None:
            state.set(directory, None if restored else _UNKNOWN)
            raise BuildError(err.slogan, help=err.help) from err
        state.set(directory, {
            'patches' : properties,
            'fingerprint' : (await fingerprint()) if pristine else None,
        })
