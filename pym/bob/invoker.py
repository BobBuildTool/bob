# Bob Build Tool
# Copyright (C) 2020  Jan Klötzke
#
# SPDX-License-Identifier: GPL-3.0-or-later

from .errors import BuildError
from .input.checkout import CheckoutAssert
from .scm import getScm
from .stringparser import Env
from .tty import Unbuffered, WarnOnce
from .utils import removePath, emptyDirectory, isWindows
from enum import Enum
from shlex import quote
import asyncio
import concurrent.futures
import datetime
import io
import locale
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile

__all__ = ['InvocationMode', 'Invoker', 'JobserverConfig']

invalidMakeflags = WarnOnce("Unable to parse MAKEFLAGS environment variable!")

class JobserverConfig:
    def __init__(self, jobs=1):
        self.__type = None
        self.__jobs = jobs

    @classmethod
    def fromMakeflags(cls, makeflags):
        self = JobserverConfig()
        if not makeflags:
            return self

        jobs = None
        server = None
        for i in makeflags.split(" "):
            if i.startswith("-j"):
                try:
                    jobs = int(i[2:])
                except ValueError:
                    invalidMakeflags.show(makeflags)
            elif i.startswith("--jobserver-auth="):
                server = i[17:]

        if not jobs or not server:
            return self

        if server.startswith("fifo:"):
            self.__type = 'fifo'
            self.__path = server[5:]
        else:
            try:
                r, w = server.split(",")
                r, w, = int(r), int(w)
                if r >= 0 and w >= 0:
                    self.__type = 'pipe'
                    self.__rd = r
                    self.__wr = w
            except ValueError:
                invalidMakeflags.show(makeflags)

        if self.__type is not None:
            self.__jobs = jobs

        return self

    @classmethod
    def fromPipe(cls, jobs, rd, wr):
        self = JobserverConfig(jobs)
        self.__type = 'pipe'
        self.__rd = rd
        self.__wr = wr
        return self

    @classmethod
    def fromFifo(cls, jobs, path):
        self = JobserverConfig(jobs)
        self.__type = 'fifo'
        self.__path = path
        return self

    def __bool__(self):
        return self.__type is not None

    def jobs(self):
        return self.__jobs

    def isPipe(self):
        return self.__type == 'pipe'

    def isFifo(self):
        return self.__type == 'fifo'

    def fifoPath(self):
        return self.__path

    def pipeFds(self):
        if self.__type == 'pipe':
            return [self.__rd, self.__wr]
        else:
            return []

    def updateSpec(self, spec):
        if self.__type is None:
            return

        makeFlags = [ f for f in spec.env.get("MAKEFLAGS", "").split(" ")
                      if not f.startswith("-j") and not f.startswith("--jobserver-auth=") ]

        makeFlags += [f"-j{self.__jobs}"]
        if self.__type == 'pipe':
            makeFlags += [f"--jobserver-auth={self.__rd},{self.__wr}"]
        elif self.__type == 'fifo':
            if spec.fatSandbox:
                makeFlags += [f"--jobserver-auth=fifo:/tmp/bob-jobserver"]
            else:
                makeFlags += [f"--jobserver-auth=fifo:{self.__path}"]

        spec.env["MAKEFLAGS"] = " ".join(makeFlags)


class InvocationError(Exception):
    def __init__(self, returncode, what):
        self.returncode = returncode
        self.what = what

class CmdFailedError(InvocationError):
    def __init__(self, cmd, returncode):
        super().__init__(returncode, "Command '{}' returned exit status {}".format(cmd, returncode))
        self.cmd = cmd

class FinishedProcess:
    def __init__(self, returncode, stdout, stderr):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr

class BlackHole:
    def write(self, data):
        pass
    def close(self):
        pass

DEVNULL = BlackHole()

class LogWriteProtocol(asyncio.SubprocessProtocol):
    def __init__(self, exitFuture, logFile, stdOut, stdErr):
        self.__exit = exitFuture
        self.__logFile = logFile
        self.__stdOut = stdOut
        self.__stdErr = stdErr

    def connection_made(self, transport):
        """Process is running and pipes have been connected"""
        self.__transport = transport

    def connection_lost(self, exc):
        """Process exited and all pipes have been disconnected"""
        self.__exit.set_result(self.__transport.get_returncode())
        self.__transport = None

    def pipe_data_received(self, fd, data):
        self.__logFile.write(data)
        if fd == 1:
            for f in self.__stdOut: f.write(data)
        elif fd == 2:
            for f in self.__stdErr: f.write(data)


__sandboxHelperPath = None

def getSandboxHelperPath():
    global __sandboxHelperPath
    if __sandboxHelperPath is None:
        # If Bob is run from the source directly we have to make sure that
        # the sandbox helper is up-to-date and use it from there. Otherwise
        # we assume that Bob is properly installed and that
        # bob-namespace-sandbox is in $PATH.
        try:
            from .develop.make import makeSandboxHelper
            sandboxHelper = makeSandboxHelper()
        except ImportError:
            # Determine absolute path here. We set $PATH when running in
            # the sandbox so we might not find it anymore.
            sandboxHelper = shutil.which("bob-namespace-sandbox")
            if sandboxHelper is None:
                raise BuildError("Could not find bob-namespace-sandbox in $PATH! Please check your Bob installation.")

        __sandboxHelperPath = sandboxHelper

    return __sandboxHelperPath


class InvocationMode(Enum):
    CALL = 'call'
    SHELL = 'shell'
    UPDATE = 'update'
    EXEC = 'exec'

class Invoker:
    def __init__(self, spec, preserveEnv, noLogFiles, showStdOut, showStdErr,
                 trace, redirect, executor=None):
        self.__spec = spec
        self.__cwd = spec.workspaceWorkspacePath
        self.__preserveEnv = preserveEnv
        if preserveEnv:
            self.__env = os.environ.copy()
        else:
            self.__env = { k:v for (k,v) in os.environ.items()
                                         if k in spec.envWhiteList }
        self.__logFileName = None if noLogFiles else spec.logFile
        self.__logFile = DEVNULL
        self.__makeJobServer = JobserverConfig()
        self.__trace = trace
        self.__sandboxHelperPath = None
        self.__stdioBuffer = io.BytesIO() if redirect else None
        self.__warnedDuplicates = { '' }
        self.__executor = executor

        # Redirection is a bit complicated. We have to consider two levels: the
        # optional log file and the console.
        #
        #  * If there is a logfile then _all_ output is captured there.
        #  * What is printed is determined by the showStdOut/showStdErr knobs
        #  * Either the prints are sent to stdout/err or to the __stdioBuffer
        #    if all output is redirected/captured
        #  * If no log file and no redirection is used then the real tty should
        #    be used to let the called applications use all tty features (e.g.
        #    colors).
        if redirect:
            # Everything is redirected into a local buffer. Nothing is printed
            # on the console.
            self.__stdin = subprocess.DEVNULL
            if noLogFiles:
                self.__stdout = subprocess.PIPE if showStdOut else subprocess.DEVNULL
                self.__stderr = subprocess.PIPE if showStdErr else subprocess.DEVNULL
            else:
                self.__stdout = self.__stderr = subprocess.PIPE
            self.__stdoutStream = self.__stdioBuffer if showStdOut else DEVNULL
            self.__stderrStream = self.__stdioBuffer if showStdErr else DEVNULL
        else:
            # Depending on the verbosity some output is visible on the tty.
            self.__stdin = None
            if noLogFiles:
                self.__stdout = None if showStdOut else subprocess.DEVNULL
                self.__stderr = None if showStdErr else subprocess.DEVNULL
            else:
                self.__stdout = self.__stderr = subprocess.PIPE
            self.__stdoutStream = Unbuffered(sys.stdout.buffer) if showStdOut else DEVNULL
            self.__stderrStream = Unbuffered(sys.stderr.buffer) if showStdErr else DEVNULL

    def __openLog(self, header=None):
        # Create log file
        if self.__logFileName:
            self.__logFile = open(self.__logFileName, "ab", buffering=0)
            self.__logFile.write("### START: {}{}\n"
                .format(datetime.datetime.now().ctime(),
                        (" (" + header + ")") if header else "")
                .encode(locale.getpreferredencoding()))
        else:
            self.__logFile = DEVNULL

    def __closeLog(self, lastExit):
        try:
            self.__logFile.write("### END({}): {}\n"
                .format(lastExit, datetime.datetime.now().ctime())
                .encode(locale.getpreferredencoding()))
            self.__logFile.close()
            self.__logFile = DEVNULL
        except OSError as e:
            self.error("Cannot close log file:", str(e))

    async def __runCommand(self, args, cwd, stdout=None, stderr=None,
                           check=False, env=None, universal_newlines=True,
                           errors='replace', specEnv=True, **kwargs):
        cmd = " ".join(quote(a) for a in args)
        self.trace(cmd)

        _env = self.__env.copy()
        if specEnv: _env.update(self.__spec.env)
        if env is not None: _env.update(env)
        env = _env

        if stdout == True:
            # If stdout should be captured we use a dedicated buffer. This
            # buffer is then returned to the caller at child exit.
            stdoutRedir = subprocess.PIPE
            stdoutStreams = [io.BytesIO()]
            if self.__trace:
                # Only show stdout to the user if the command is traced.
                # Otherwise it is unclear where it came from.
                stdoutStreams.append(self.__stdoutStream)
        elif stdout == False:
            stdoutRedir = subprocess.DEVNULL
            stdoutStreams = []
        elif stdout is None:
            stdoutRedir = self.__stdout
            stdoutStreams = [self.__stdoutStream]
        else:
            stdoutRedir = stdout
            stdoutStreams = []

        if stderr == True:
            # If stderr should be captured we use a dedicated buffer. This
            # buffer is then returned to the caller at child exit.
            stderrRedir = subprocess.PIPE
            stderrStreams = [io.BytesIO()]
            if self.__trace:
                # Only show stderr to the user if the command is traced.
                # Otherwise it is unclear where it came from.
                stderrStreams.append(self.__stderrStream)
        elif stderr == False:
            stderrRedir = subprocess.DEVNULL
            stderrStreams = []
        elif stderr is None:
            stderrRedir = self.__stderr
            stderrStreams = [self.__stderrStream]
        else:
            stderrRedir = stderr
            stderrStreams = []

        # Sanity check on Windows that there are no environment variables that
        # differ only in case. The Windows envrionment is used case insensitive
        # by libc getenv() but the kernel passes the variables as-is. We warn
        # only about variables that are defined in the recipe. It's not our
        # business if the inherited OS environment already has duplicates.
        if isWindows():
            duplicates = set()
            definedEnvVars = set(self.__spec.env.keys())
            allEnvVars = set(env.keys()) | definedEnvVars
            for i in definedEnvVars:
                matchedVars = [ v for v in allEnvVars if v.upper() == i.upper() ]
                if len(matchedVars) > 1:
                    duplicates.add(" vs. ".join(sorted(matchedVars)))
            duplicates = ", ".join(sorted(duplicates))
            if duplicates not in self.__warnedDuplicates:
                self.warn("Duplicate environment variables:", duplicates+"!",
                    "It is unspecified which variant is used by the invoked processes.")
                self.__warnedDuplicates.add(duplicates)

        loop = asyncio.get_event_loop()
        exitFuture = asyncio.Future()
        try:
            transport, protocol = await loop.subprocess_exec(
                lambda: LogWriteProtocol(exitFuture, self.__logFile,
                                         stdoutStreams, stderrStreams),
                *args,
                stdin=self.__stdin, stdout=stdoutRedir, stderr=stderrRedir,
                env=env, cwd=cwd,
                **kwargs, pass_fds=self.__makeJobServer.pipeFds())
        except OSError as e:
            self.fail(str(e), returncode=127)

        try:
            ret = await exitFuture
        finally:
            transport.close()
        if check and ret != 0:
            raise CmdFailedError(cmd, ret)

        if stdout == True:
            if universal_newlines:
                stdoutStreams[0].seek(0)
                stdoutBuf = io.TextIOWrapper(stdoutStreams[0], errors=errors).read()
            else:
                stdoutBuf = stdoutStreams[0].getvalue()
        else:
            stdoutBuf = None

        if stderr == True:
            if universal_newlines:
                stderrStreams[0].seek(0)
                stderrBuf = io.TextIOWrapper(stderrStreams[0], errors=errors).read()
            else:
                stderrBuf = stderrStreams[0].getvalue()
        else:
            stderrBuf = None

        return FinishedProcess(ret, stdoutBuf, stderrBuf)

    def __getFatSandboxCmds(self, sandboxDir):
        if sys.platform != "linux":
            self.fail("Sandbox builds are only supported on Linux!")

        cmdArgs = [ getSandboxHelperPath() ]
        #FIXME: if verbosity >= 4: cmdArgs.append('-D')
        cmdArgs.extend(["-S", sandboxDir])
        cmdArgs.extend(["-H", "bob"])
        sandboxRootFs = os.path.abspath(self.__spec.sandboxRootWorkspace)
        for f in os.listdir(sandboxRootFs):
            cmdArgs.extend(["-M", os.path.join(sandboxRootFs, f), "-m", "/"+f])

        skipOpt = "nojenkins" if self.__spec.isJenkins else "nolocal"
        substEnv = Env(self.__env)
        for (hostPath, sndbxPath, options) in self.__spec.sandboxHostMounts:
            if skipOpt in options: continue
            hostPath = substEnv.substitute(hostPath, hostPath, False)
            if "nofail" in options:
                if not os.path.exists(hostPath): continue
            sndbxPath = substEnv.substitute(sndbxPath, sndbxPath, False)
            cmdArgs.extend(["-M", hostPath])
            if "rw" in options:
                cmdArgs.extend(["-w", sndbxPath])
            elif hostPath != sndbxPath:
                cmdArgs.extend(["-m", sndbxPath])

        if self.__spec.sandboxUser == "root":
            cmdArgs.append("-r")
        elif self.__spec.sandboxUser == "$USER":
            cmdArgs.append("-i")
        else:
            assert self.__spec.sandboxUser == "nobody"

        return cmdArgs

    def __getSlimSandboxCmds(self, sandboxDir, includeDir):
        if sys.platform != "linux":
            self.fail("Sandbox builds are only supported on Linux!")

        sandboxTmpDir = os.path.join(sandboxDir, "sandbox")
        os.mkdir(sandboxTmpDir)
        whiteoutTmpDir = os.path.join(sandboxDir, "whiteout")
        os.mkdir(whiteoutTmpDir)

        cmdArgs = [ getSandboxHelperPath() ]
        cmdArgs.extend(["-S", sandboxTmpDir])
        cmdArgs.append("-i")

        # The caller has already created a "tmp" directory in includeDir.
        # Mount it writable at the right path.
        cmdArgs.extend(["-M", os.path.join(includeDir, "tmp"), "-w", "/tmp"])

        # Mount only the white listed host directories read-only. Entries that
        # do not exist on this host are skipped. The paths are sorted so that
        # a parent directory is always mounted before its children.
        mounts = set(os.path.normpath(m) for m in self.__spec.slimSandboxMounts)
        for m in sorted(mounts):
            if m == "/tmp": continue
            if not os.path.exists(m): continue
            cmdArgs.extend(["-M", m, "-m", m])

        # Whiteout current directory. Other workspaces should only be visible
        # if they are a depdendency.
        cmdArgs.extend(["-M", whiteoutTmpDir, "-w", os.getcwd()])

        return cmdArgs

    @staticmethod
    def ensureSandboxUsable():
        if sys.platform != "linux":
            # We just ignore the problem. On Windows the user will get a proper
            # error message when the step is executed. Worse, the sandbox is
            # always enabled on "bob build" which would trigger a false alarm
            # here...
            return

        try:
            ret = subprocess.run([getSandboxHelperPath(), "-C"], stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL).returncode
            if ret != 0:
                msg = None
                knobs = [("/proc/sys/kernel/unprivileged_userns_clone", "1"),
                         ("/proc/sys/kernel/apparmor_restrict_unprivileged_userns", "0")]
                for knob, expected_val in knobs:
                    try:
                        with open(knob) as f:
                            if f.read().strip() != expected_val:
                                msg = f"Make sure {knob} is {expected_val}."
                                break
                    except FileNotFoundError:
                        pass
                    except OSError:
                        msg = f"Make sure {knob} is {expected_val}."
                        break

                if not msg and any(k.startswith("NONO_") for k, v in os.environ.items()):
                    msg = f"The nono sandbox does not support nested unprivileged containers. See https://github.com/nolabs-ai/nono/issues/1980."

                if not msg:
                    msg = f"Not sure why that is exactly. Please consider opening a bug report at https://github.com/BobBuildTool/bob."

                raise BuildError("Your system does not support unprivileged containers! You need to build without sandbox (--no-sandbox).",
                                 help=f"{msg} In case you use Docker, consider using the 'unconfined' seccomp profile."
                                      " See https://bob-build-tool.readthedocs.io/en/latest/installation.html#sandbox-capabilities for more details.",
                                 returncode=3)
        except OSError as e:
            raise BuildError("Error executing sandbox helper: " + str(e))

    def __wrapSandbox(self, realScriptFile, execScriptFile, callArgs, tmpDir):
        # Wrap call into sandbox if requested
        if self.__spec.hasSandbox:
            # Every invocation gets its own, freshly created sandbox root.
            # This is required because a single Invoker may run more than one
            # sandboxed command (e.g. in 'exec' mode) and the sandbox helper
            # does not tolerate a pre-populated root.
            sandboxDir = tempfile.mkdtemp(dir=tmpDir)
            if self.__spec.fatSandbox:
                # The fat sandbox uses the sandbox root as its new root file
                # system, i.e. "tmp" must exist as a real (writable)
                # directory therein. Re-create the include files there by
                # hard linking them instead of relying on a bind mount so
                # that the jobserver FIFO can still be mounted underneath it.
                includeTmpDir = os.path.join(tmpDir, "tmp")
                sandboxTmpDir = os.path.join(sandboxDir, "tmp")
                os.mkdir(sandboxTmpDir)
                for name in os.listdir(includeTmpDir):
                    os.link(os.path.join(includeTmpDir, name),
                             os.path.join(sandboxTmpDir, name))
                cmdArgs = self.__getFatSandboxCmds(sandboxDir)
            else:
                assert self.__spec.slimSandbox
                cmdArgs = self.__getSlimSandboxCmds(sandboxDir, tmpDir)

            cmdArgs.extend(["-M", os.path.abspath(realScriptFile), "-m"
                , execScriptFile])

            # Prevent network access
            if not self.__spec.netAccess: cmdArgs.append('-n')

            # Create empty env file. Otheriwse bind mount fails.
            if self.__spec.envFile:
                with open(self.__spec.envFile, "wb"): pass
                cmdArgs.extend(["-M", os.path.abspath(self.__spec.envFile), "-w", "/bob/env"])

            # Mount workspace writable and all dependencies read-only
            cmdArgs.extend(["-M", os.path.abspath(self.__spec.workspaceWorkspacePath),
                            "-w", os.path.abspath(self.__spec.workspaceExecPath)])
            cmdArgs.extend(["-W", os.path.abspath(self.__spec.workspaceExecPath) ])
            for argWorkspacePath, argExecPath in self.__spec.depMounts:
                cmdArgs.extend(["-M", os.path.abspath(argWorkspacePath),
                                "-m", os.path.abspath(argExecPath)])

            # Mount the audit trails of all dependencies read-only
            for _, auditStoragePath, auditExecPath in self.__spec.allAudits:
                cmdArgs.extend(["-M", os.path.abspath(auditStoragePath),
                                "-m", os.path.abspath(auditExecPath)])

            # Mount jobserver FIFO into sandbox
            if self.__makeJobServer.isFifo():
                fifo = os.path.abspath(self.__makeJobServer.fifoPath())
                cmdArgs.extend(["-M", fifo,
                                "-w", "/tmp/bob-jobserver" if self.__spec.fatSandbox else fifo])

            # Command follows. Stop parsing options.
            cmdArgs.append("--")

            # Hard override of PATH. The sandbox helper is found by an absolute path!
            if self.__spec.fatSandbox:
                env = { "PATH" : ":".join(self.__spec.sandboxPaths) }
            else:
                env = None
        else:
            cmdArgs = []
            env = None
        cmdArgs.extend(callArgs)
        return cmdArgs, env

    async def executeStep(self, mode, workspaceCreated, clean=False, keepSandbox=False,
                           commands=None):
        # make permissions predictable
        os.umask(0o022)

        tmpDir = None
        ret = 1
        try:
            self.__openLog()

            # Create temporary directory for the script file (or others as
            # needed by the particular scripting engine). This directory is
            # also used as ephemeral sandbox container.
            tmpDir = tempfile.mkdtemp()

            # Create /tmp in sandbox container. Receives included files and
            # needs to be there anyway.
            os.mkdir(os.path.join(tmpDir, "tmp"), 0o755)
            for name, content in self.__spec.includedFiles.items():
                fn = os.path.join(tmpDir, "tmp", name)
                with open(fn, "wb") as f:
                    f.write(content)
                # Set explicit mode to retain Bob 0.19 behaviour.
                os.chmod(fn, stat.S_IREAD|stat.S_IWRITE)

            # prepare workspace
            clean = self.__spec.clean if self.__spec.clean is not None else clean
            if not os.path.isdir(self.__spec.workspaceWorkspacePath):
                os.makedirs(self.__spec.workspaceWorkspacePath, exist_ok=True)
                workspaceCreated = True
            elif clean and mode not in (InvocationMode.SHELL, InvocationMode.EXEC):
                emptyDirectory(self.__spec.workspaceWorkspacePath)
                workspaceCreated = True

            if mode == InvocationMode.EXEC:
                # Every command is set up, sandboxed and executed on its own.
                # Execution stops at the first command that fails.
                for command in commands:
                    realScriptFile, execScriptFile, callArgs = self.__spec.language.setupExec(
                        self.__spec, tmpDir, self.__preserveEnv, self.__trace, command)
                    cmdArgs, env = self.__wrapSandbox(realScriptFile, execScriptFile,
                                                       callArgs, tmpDir)
                    await self.checkCommand(cmdArgs, env=env, specEnv=False)
            else:
                # setup script and arguments
                if mode == InvocationMode.SHELL:
                    realScriptFile, execScriptFile, callArgs = self.__spec.language.setupShell(
                        self.__spec, tmpDir, self.__preserveEnv)
                elif mode == InvocationMode.CALL:
                    realScriptFile, execScriptFile, callArgs = self.__spec.language.setupCall(
                        self.__spec, tmpDir, self.__preserveEnv, self.__trace)
                elif mode == InvocationMode.UPDATE:
                    realScriptFile, execScriptFile, callArgs = self.__spec.language.setupUpdate(
                        self.__spec, tmpDir, self.__preserveEnv, self.__trace)
                else:
                    raise AssertionError("not reached")

                cmdArgs, env = self.__wrapSandbox(realScriptFile, execScriptFile, callArgs, tmpDir)

                if mode == InvocationMode.SHELL:
                    ret = await self.callCommand(cmdArgs, env=env, specEnv=False)
                elif mode in (InvocationMode.CALL, InvocationMode.UPDATE):
                    for scm in self.__spec.preRunCmds:
                        scm = getScm(scm)
                        if mode == InvocationMode.UPDATE and not scm.isLocal():
                            continue # Skip non-local SCMs on update-only
                        try:
                            await scm.invoke(self, workspaceCreated)
                        except CmdFailedError as e:
                            self.error(scm.getSource(), "failed")
                            self.error(e.what)
                            raise
                        except Exception:
                            self.error(scm.getSource(), "failed")
                            raise
                    await self.checkCommand(cmdArgs, env=env, specEnv=False)
                    for a in self.__spec.postRunCmds:
                        a = CheckoutAssert(a)
                        try:
                            await a.invoke(self)
                        except Exception:
                            self.error(a.getSource(), "failed")
                            raise
                else:
                    raise AssertionError("not reached")

            # everything went well
            ret = 0

        except OSError as e:
            self.error("Something went wrong:", str(e))
            ret = 1
        except InvocationError as e:
            ret = e.returncode
        finally:
            if tmpDir is not None:
                if not self.__spec.hasSandbox or not keepSandbox:
                    try:
                        removePath(tmpDir)
                    except OSError as e:
                        self.error("Error removing sandbox:", str(e))
                elif self.__spec.hasSandbox:
                    self.info("Keeping sandbox image at", tmpDir)
            self.__closeLog(ret)

        return ret

    async def executeFingerprint(self, keepSandbox=False):
        # make permissions predictable
        os.umask(0o022)

        tmpDir = None
        proc = None
        ret = -1
        stdout = stderr = b''
        try:
            self.__openLog("fingerprint")

            # The fingerprint is always exectuted in a temporary directory
            tmpDir = tempfile.mkdtemp(dir=os.getcwd(), prefix=".bob-")

            # Wrap call into sandbox if requested
            env = {}
            if self.__spec.fatSandbox:
                env["BOB_CWD"] = "/bob/fingerprint"
                env["PATH"] = ":".join(self.__spec.sandboxPaths)

                # Setup workspace
                cmdArgs = self.__getFatSandboxCmds(tmpDir)
                cmdArgs.extend(["-d", "/tmp"])
                cmdArgs.extend(["-d", "/bob/fingerprint"])
                cmdArgs.extend(["-W", "/bob/fingerprint"])

                # Prevent network access
                cmdArgs.append('-n')

                # Command follows. Stop parsing options.
                cmdArgs.append("--")
            else:
                env["BOB_CWD"] = tmpDir
                cmdArgs = []

            cmdArgs += self.__spec.language.setupFingerprint(self.__spec, env, self.__trace)
            proc = await self.__runCommand(cmdArgs, tmpDir, env=env,
                universal_newlines=False, stdout=True, stderr=True,
                specEnv=False)
            ret = proc.returncode
            stdout = proc.stdout
            stderr = proc.stderr

        except InvocationError as e:
            ret = e.returncode
            raise BuildError(e.what)
        finally:
            if tmpDir is not None:
                if not self.__spec.fatSandbox or not keepSandbox:
                    try:
                        removePath(tmpDir)
                    except OSError as e:
                        self.error("Error removing sandbox:", str(e))
                elif self.__spec.fatSandbox:
                    self.info("Keeping sandbox image at", tmpDir)
            self.__closeLog(ret)

        return (ret, stdout, stderr)

    async def executeScmSwitch(self, scm, oldSpec):
        # make permissions predictable
        os.umask(0o022)

        ret = 1
        try:
            self.__openLog("SCM inline switch")
            try:
                await scm.switch(self, getScm(oldSpec))
            except CmdFailedError as e:
                self.error(scm.getSource(), "failed")
                self.error(e.what)
                raise
            except Exception:
                self.error(scm.getSource(), "failed")
                raise

            # everything went well
            ret = 0

        except OSError as e:
            self.error("Something went wrong:", str(e))
            ret = 1
        except InvocationError as e:
            ret = e.returncode
        finally:
            self.__closeLog(ret)

        return ret

    async def runCommand(self, args, cwd=None, **kwargs):
        cwd = os.path.join(self.__cwd, cwd) if cwd else self.__cwd
        ret = await self.__runCommand(args, cwd, **kwargs)
        return ret

    async def callCommand(self, args, cwd=None, retries=0, success=0, **kwargs):
        cwd = os.path.join(self.__cwd, cwd) if cwd else self.__cwd
        while True:
            ret = await self.__runCommand(args, cwd, **kwargs)
            if (ret == success) or (retries == 0):
                break
            await asyncio.sleep(3)
            retries -= 1
        return ret.returncode

    async def checkCommand(self, args, cwd=None, retries=0, **kwargs):
        cwd = os.path.join(self.__cwd, cwd) if cwd else self.__cwd
        while retries != 0:
            ret = await self.__runCommand(args, cwd, **kwargs)
            if ret.returncode == 0:
                return
            await asyncio.sleep(3)
            retries -= 1
        if retries == 0:
            await self.__runCommand(args, cwd, check=True, **kwargs)

    async def checkOutputCommand(self, args, cwd=None, **kwargs):
        cwd = os.path.join(self.__cwd, cwd) if cwd else self.__cwd
        ret = await self.__runCommand(args, cwd, stdout=True, check=True, **kwargs)
        return ret.stdout.rstrip()

    def __print(self, *args, file=DEVNULL, **kwargs):
        buf = io.StringIO()
        print(*args, **kwargs, file=buf)
        binbuf = buf.getvalue().encode(locale.getpreferredencoding())
        file.write(binbuf)
        self.__logFile.write(binbuf)
        return buf.getvalue()

    def trace(self, *args, **kwargs):
        if self.__trace:
            return self.__print("+", *args, **kwargs, file=self.__stderrStream)

    def info(self, *args, **kwargs):
        return self.__print("Info:", *args, **kwargs, file=self.__stderrStream)

    def warn(self, *args, **kwargs):
        return self.__print("Warning:", *args, **kwargs, file=self.__stderrStream)

    def error(self, *args, **kwargs):
        return self.__print("Error:", *args, **kwargs, file=self.__stderrStream)

    def fail(self, *args, returncode=1, **kwargs):
        what = self.error(*args, **kwargs)
        raise InvocationError(returncode, what)

    def joinPath(self, *paths):
        return os.path.join(self.__cwd, *paths)

    def getStdio(self):
        return self.__stdioBuffer.getvalue().decode(
            locale.getpreferredencoding(), 'replace')

    def setMakeJobserver(self, jobserverCfg):
        jobserverCfg.updateSpec(self.__spec)
        self.__makeJobServer = jobserverCfg

    async def runInExecutor(self, func, *args):
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(self.__executor, func, *args)
