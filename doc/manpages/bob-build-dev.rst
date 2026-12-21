Building packages
-----------------

The ``PACKAGE`` arguments are package paths, which can match more than one
package. See :ref:`bobpaths(7) <manpage-bobpaths>` for the syntax. All matching
packages are built, including their dependencies, unless ``-n`` is given.

Each package is built by up to three steps. The checkout step fetches the
sources, the build step compiles them and the package step assembles the final
result. Bob tracks the inputs of every step and skips it if nothing has changed
since its last execution. If a binary archive is configured (see
:ref:`configuration-config-archive`), the result of a package may be downloaded
instead of being built. The ``--download`` option controls which packages are
downloaded.

At the end of a successful build, the workspace paths of the built packages are
printed. Scripts should use :ref:`bob query-path <manpage-bob-query-path>` to
query them. With ``--destination``, the results are additionally copied to the
given directory.

Build tree location
-------------------

The build can be done directly in the project root directory or in a separate build
directory. To build outside of the project directory, the build-tree must first
be initialized with :ref:`bob init <manpage-bob-init>`. Any number of build
trees may refer to the same project. Inside the external build-tree, there may
be a dedicated ``default.yaml``, overriding settings from the project.
Likewise, there can be a dedicated *layer configuration* ``config.yaml`` file
in the external build-tree.

By default, managed layers are updated by the command before the build, unless
the ``--build-only`` option is given.

Sandboxing
----------

Sandboxing allows to execute the build steps in ephemeral containers. The
feature is currently available on Linux only. There are different aspects to
sandboxing:

1. Isolating from the host environment. By using a project defined sandbox
   image, the build environment is made independent of the host Linux
   distribution.
2. Controlling the accessible project paths. Only declared dependencies are
   accessible read-only. The build workspace is the only writable path (despite
   ``/tmp``). All other project paths are not not accessible at all.
3. Providing stable execution paths. Sometimes the build path is leaking into
   the created binaries. Inside the sandbox environment, the paths can be made
   reproducible.

.. only:: not man

    To accommodate for different use cases, five different sandbox modes are
    supported by Bob. They differ in their degree of isolation and execution path
    stability:

    +----------------------+--------------------------------+------------------------------------------+
    | Mode                 | Packages without sandbox image | Packages with sandbox image              |
    |                      +-------------+------------------+-----------+-------------+----------------+
    |                      | Isolation   | Execution path   | Isolation | Image used? | Execution path |
    +======================+=============+==================+===========+=============+================+
    | ``--no-sandbox``     | \-          |  Workspace       |  \-       | n/a         | Workspace      |
    +----------------------+-------------+------------------+-----------+-------------+----------------+
    | ``--sandbox``        | \-          |  Workspace       |  Yes      | Yes         | Stable         |
    +----------------------+-------------+------------------+-----------+-------------+----------------+
    | ``--slim-sandbox``   | Yes         |  Workspace       |  Yes      | \-          | Workspace      |
    +----------------------+-------------+------------------+-----------+-------------+----------------+
    | ``--dev-sandbox``    | Yes         |  Workspace       |  Yes      | Yes         | Workspace      |
    +----------------------+-------------+------------------+-----------+-------------+----------------+
    | ``--strict-sandbox`` | Yes         |  Stable          |  Yes      | Yes         | Stable         |
    +----------------------+-------------+------------------+-----------+-------------+----------------+

    The overall behaviour depends on the availability of a sandbox image. Such
    an image must be provided by a recipe via
    :ref:`configuration-recipes-provideSandbox` and the sandbox image must have
    been picked up by a ``use: [sandbox]`` dependency.

    The execution path is the path where the checkout/build/packageScript is
    executed. This is usually the *workspace* path but some modes use a
    *stable* path instead. Stable paths start with ``/bob/...`` and are computed
    from the :term:`Variant-Id` of the step. An unchanged step will always be
    executed at the same stable path in a sandbox.

Using ``--no-sandbox`` will not use any sandboxing features and all build steps
are executed without any isolation on the build host. The ``--sandbox`` option
will provide partial isolation only if a sandbox image is available for a package.
Inside the sandbox image all paths are stable, i.e. independent of the
workspace path. As a light-weight alternative, the ``--slim-sandbox`` option
will always provide isolation but an available sandbox image is not used and
all workspace paths are retained. Likewise, the ``--dev-sandbox`` option will
also provide full isolation but an available sandbox image is used. The
``--strict-sandbox`` option further uses stable paths consistently.

Configuring defaults
--------------------

The defaults of most options can be changed in the
:ref:`configuration-config-commands` section of the user configuration, e.g. in
``default.yaml``. Options that are given on the command line take precedence.
Options that can be given more than once (e.g. ``--always-checkout``) are
appended to the configured list instead. Use ``bob -i`` to ignore the
configured defaults.

Additionally, the :ref:`configuration-config-hooks` ``preBuildHook`` and
``postBuildHook`` can be configured. They are run before and after the build.

Options
-------

``--always-checkout RE``
    Always checkout packages that match the regular expression pattern ``RE``.
    The option may be given more than once. In this case all patterns will be
    checked.

    Bob may skip the checkout of packages where a correct binary artifact can
    be downloaded from an archive. While this can dramatically decrease the
    build time of large projects it can hamper actually changing and rebuilding
    the packages with modifications. Use this option to instruct Bob to always
    checkout the sources of the packages that you may want to modify.

    This option will just make sure that the sources of matching packages are
    checked out. Bob will still try to find matching binary artifacts to skip
    the actual compilation of these packages. See the ``--download`` and
    ``--download-layer`` option to control what is built and what is downloaded.

``--attic``
    Move checkout workspace to attic if inline SCM switching is not possible.
    This is the default.

    If an SCM was changed in a recipe, Bob tries to update the existing source
    workspace in place, e.g. by switching the branch of a git repository. If
    this is not possible, the old SCM directory is moved into the ``attic``
    directory next to the source workspace and a fresh checkout is done. Use
    ``bob status --attic`` to inspect and ``bob clean --attic`` to remove
    these directories. See ``--no-attic`` for the inverse option.

``--audit``
    Generate an audit trail when building.

    This is the default unless the user changed it in ``default.yaml``.

``--check-deps``
    Verify that steps do not modify the workspaces of their dependencies.

    Steps must only ever change their own workspace. All other workspaces that
    are visible to a step (e.g. the sources of the package, its dependencies
    and tools) must be left untouched. Inside a sandbox this is enforced by
    mounting these workspaces read-only. When a step is executed without a
    sandbox, Bob cannot prevent such modifications. With this option, Bob will
    hash all dependency workspaces before and after executing a step outside
    of a sandbox and fail the build if any of them was modified.

    Modified build and package workspaces are invalidated and will be rebuilt
    on the next invocation. Steps that are executed in a sandbox are not
    checked because they cannot modify their dependencies anyway.

    This is the default for release mode builds (*bob build*). See
    ``--no-check-deps`` for the inverse option.

    .. note::
       If more than one step is executed concurrently (``-j``), the error might
       be attributed to the wrong step because they may share common
       dependencies.

``--clean``
    Do clean builds by clearing the build directory before executing the build
    commands. It will *not* clean all build results (e.g. like ``make clean``)
    but rather make sure that no old build artifacts are in the workspace when
    a package is rebuilt. To actually force a rebuild (even though nothing has
    changed) use ``-f``.

    This is the default for release mode builds. See ``--incremental`` for the
    inverse option.

``--clean-checkout``
    Do a clean checkout if SCM state is unclean.

    Bob will check all SCMs for local changes at the start of a checkout. If a
    SCM checkout is tainted (e.g. dirty, switched branch, unpushed commits,
    ...) Bob will move it into the attic and do a fresh checkout.

    Use this option if you are not sure about the state of the source code. You
    can also use ':ref:`bob status <manpage-bob-status>`' to check the state
    without changing it.

``--destination DEST``
    Destination of build result (will be overwritten!)

    All build results are copied recursively into the given folder. Colliding
    files will be overwritten but other existing files or directories are kept.
    Unless ``--without-provided`` is given using this option will implicitly
    enable ``--with-provided`` to build and copy all provided packages of the
    built package(s).

``--dev-sandbox``
    Enable development sandboxing.

    Always build packages in an isolated environment where only declared
    dependencies are visible. If a sandbox image is available, it is used.
    Otherwise the host paths are made read-only.

``--download MODE``
    Download from binary archive (yes, no, deps, forced, forced-deps,
    forced-fallback, packages=<regex>)

    The binary archive(s) must be configured in the
    :ref:`configuration-config-archive` section of the user configuration.
    Otherwise nothing is downloaded. The following modes are available:

    no
      Build the given packages and their dependencies from sources.
    yes
      Download the given packages and their dependencies. If a download
      fails, the package is built from sources. This is the default for
      release mode.
    forced
      Like ``yes`` above, but fail if any download fails.
    deps
      Download the dependencies of the given packages but always build the
      given packages themselves. If the download of a dependency fails, it is
      built from sources. This is the default for develop mode.
    forced-deps
      Like ``deps`` above, but fail if the download of any dependency fails.
    forced-fallback
      Combination of ``forced`` and ``forced-deps``: try to download the given
      packages. If this fails, build them but the download of their
      dependencies must succeed.
    packages=<regex>
      Download only packages whose name matches the given regular expression.
      The regular expression may match anywhere in the package name. All other
      packages are built from sources. If a download fails, the package is
      built from sources too.

``--download-layer MODE``
    Download from binary archive for layer (yes=<regex>, no=<regex>,
    forced=<regex>)

    Acts like ``--download`` but only for packages whose recipe is from a layer
    that matches the given regular expression. The ``--download`` mode is
    overridden for these packages. The regular expression must match at the
    beginning of the layer name. Nested layers are named by their path, e.g.
    ``outer/inner``. Packages of the project root recipes are not affected.

    The option can be given multiple times. If more than one regular expression
    matches a layer, the last given option wins.

    no=<regex>
      Build the packages of matching layers from sources.
    yes=<regex>
      Download the packages of matching layers. If a download fails, the
      package is built from sources.
    forced=<regex>
      Like ``yes`` above, but fail if any download fails.

``-h, --help``
    Show this help message and exit.

``--incremental``
    Reuse build directory for incremental builds.

    This is the inverse option to ``--clean``. Build workspaces will be reused
    as long as their recipes were not changed. If the recipe did change Bob
    will still do a clean build automatically.

``--install``
    Install shared packages. A shared location must have been configured so
    that Bob knows where to put the package. This is the default.

``--link-deps``
    Create symlinks to dependencies next to workspace. This is the default.

    Before a step is executed, Bob creates a ``deps`` directory next to the
    workspace of the step. It holds symlinks to the sandbox (``sandbox``), the
    used tools (``tools/<name>``) and the arguments of the step
    (``args/<NN>-<name>``). The symlinks point to the directories that hold the
    respective workspaces. This makes it easy to inspect the inputs of a step.
    The option has no effect on Windows.

``--no-check-deps``
    Do not verify that steps leave the workspaces of their dependencies
    untouched. This is the default for development mode builds (*bob dev*).
    See ``--check-deps`` for details.

``--no-install``
    Do not install shared packages if a shared location is configured.

``--no-sandbox``
    Disable sandboxing.

    All steps are executed directly on the build host. Sandbox images are not
    used and no isolation is provided. This is the default for develop mode.

``--no-shared``
    Do not use shared packages even if they are available.

``--resume``
    Resume build where it was previously interrupted.

    All packages that were built in the previous invocation of Bob are not
    checked again. In particular changes to the source code of these packages
    are not considered. Use this option to quickly resume the build if it
    failed and the error has been corrected in the failing package.

``--sandbox``
    Enable partial sandboxing.

    Build packages in an ephemeral container if a sandbox image is available
    for the package. Inside the sandbox, stable execution paths are used. In
    absence of a sandbox image, no isolation is performed. This is the default
    for release mode.

``--shared``
    Use shared packages if they are available. This is the default.

``--slim-sandbox``
    Enable slim sandboxing.

    Build packages in an isolated mount namespace. Most of the host paths
    are available read-only. Other workspaces are hidden when building a
    package unless they are a declared dependency. An optionally available
    sandbox image is *not* used.

``--strict-sandbox``
    Enable strict sandboxing.

    Always build packages in an isolated environment where only declared
    dependencies are visible. If a sandbox image is available, it is used.
    Otherwise the host paths are made read-only. The build path is always
    a reproducible, stable path.

``--upload``
    Upload to binary archive.

    All packages that were built (but not downloaded) are uploaded to the
    binary archives that have the ``upload`` flag set in the
    :ref:`configuration-config-archive` configuration. Packages that were built
    without audit trail (``--no-audit``) cannot be uploaded.

``-A, --no-audit``
    Do not generate an audit trail.

    The generation of the audit trail is usually barely noticeable. But if a
    large number of repositories is checked out it can add a significant
    overhead nonetheless. This option suppresses the generation of the audit
    trail.

    Note that it is not possible to upload such built artifacts to a binary
    archive because vital information is missing. It is also not possible to
    install shared packages that were built without audit trail for the same
    reason.

``-B, --checkout-only``
    Don't build, just check out sources. In case the project uses managed
    layers, these are updated as well.

``-D VAR=VALUE``
    Override default or set environment variable.

    Sets the variable ``VAR`` to ``VALUE``. This overrides the value possibly
    set by ``default.yaml``, config files passed by ``-c`` or any file that was
    included by either of these files. If ``=VALUE`` is omitted, the variable
    is set to the empty string. May be given more than once.

``-E``
    Preserve whole environment.

    Normally only variables configured in the whitelist are passed unchanged
    from the environment. With this option all environment variables that are
    set while invoking Bob are kept. Use with care as this might affect some
    packages whose recipes are not robust.

``-M VAR=VALUE``
    Assign the meta variable ``VAR`` to the given value in the audit trail.
    The variable can later be matched by :ref:`bob archive <manpage-archive>` as
    ``meta.VAR`` to select artifacts built by this project. Variables that are
    defined by Bob itself (e.g. ``meta.bob``) cannot be redefined! The name of
    the variable may only contain letters, digits, ``.``, ``_`` and ``-``. May
    be given more than once.

``-b, --build-only``
    Don't checkout, just build and package. Checkout scripts whose
    :ref:`configuration-recipes-checkoutUpdateIf` property was evaluated as
    true will still be run.

    If the sources of a package that needs to be built are missing then Bob
    will still check them out. This option just prevents updates of existing
    source workspaces that are fetched from remote locations. A notable
    exception is the ``import`` SCM which will still update the workspace even
    if this option is present.

    In case the project uses managed layers, the option additionally prevents
    the automatic update of these.

``-c CONFIGFILE``
    Use additional configuration file.

    The ``.yaml`` suffix is appended automatically and the configuration file
    is searched relative to the build directory, unless an absolute path
    is given. Bob will parse these user configuration files after
    *default.yaml*. They are using the same schema.

    This option can be given multiple times. The files will be parsed in the
    order as they appeared on the command line.

``-e NAME``
    Preserve environment variable.

    Unlike ``-E``, this allows the fine grained addition of single environment
    variables to the :ref:`configuration-config-whitelist`. May be given more
    than once.

``-f, --force``
    Force execution of all build steps.

    Usually Bob decides if a build step or any of its input has changed and
    will skip the execution of it if this is not the case. With this option Bob
    does not use that optimization and will execute all build steps. Packages
    that were previously downloaded from a binary archive are downloaded again.

``-j, --jobs [JOBS]``
    Specifies the number of jobs to run simultaneously.

    Any checkout/build/package step that needs to be executed are counted as a
    job. Downloads and uploads of binary artifacts are separate jobs too. If a
    job fails the other currently running jobs are still finished before Bob
    returns. No new jobs are scheduled, though, unless the ``-k`` option is
    given (see below).

    If the -j option is given without an argument, Bob will run as many jobs as
    there are processors on the machine. By default, only one job is run at a
    time.

    If Bob is invoked by ``make`` with an active job server (i.e. through the
    ``MAKEFLAGS`` environment variable), Bob will use the job server of
    ``make`` to limit the number of concurrent jobs. An explicit ``-j`` option
    overrides the job server of ``make``.

``-k, --keep-going``
    Continue as much as possible after an error.

    While the package that failed to build and all the packages that depend on
    it cannot be built either, the other dependencies are still processed.
    Normally Bob stops on the first error that is encountered.

``-lc LAYERCONFIG``
    Use additional layer configuration file.

    This configuration file is used to control the layers checkout. It supports
    only a subset of the :ref:`configuration-config` file keys, namely
    ``layersInclude``, ``layersRequire``, ``layersScmOverrides`` and
    ``layersWhitelist``.

    The ``.yaml`` suffix is appended automatically and the configuration file
    is searched relative to the build directory, unless an absolute path is
    given. This option can be given multiple times. The files will be parsed in
    the order as they appeared on the command line. Later files on the command
    line have a higher precedence.

``--no-attic``
    Do not move checkout workspace to attic if inline SCM switching is not possible.
    Instead a build error is issued.

``-n, --no-deps``
    Don't build dependencies.

    Only builds the package that was given on the command line. Bob will not
    check if the dependencies of that package are available and if they are
    up-to-date.

``--no-link-deps``
    Do not create symlinks to dependencies next to workspace.

``--normal``
    Checkout, build and package. This is the default and the inverse of
    ``--build-only`` and ``--checkout-only``.

``--no-logfiles``
    Don't write a logfile. Without this option Bob writes the output of each
    step to a ``log.txt`` file next to the workspace of the step. Because of
    the pipe-usage many tools like gcc, ls, git detect they are not running on
    a tty and disable output coloring. Disable the logfile generation to get
    the colored output back.

``-p, --with-provided``
    Build provided dependencies too. In combination with ``--destination`` this
    is the default. In any other case ``--without-provided`` is default.

``-q, --quiet``
    Decrease verbosity (may be specified multiple times)

    By default, Bob shows the executed steps and the error output of the
    scripts. With ``-q``, the error output of the scripts is suppressed and
    only important messages are shown. Given twice, Bob is even more quiet.

``-v, --verbose``
    Increase verbosity (may be specified multiple times)

    With ``-v``, Bob also shows the regular output of the executed scripts and
    additional details. With ``-vv``, the scripts are additionally traced
    while they are executed (i.e. ``set -x`` for bash). Further ``-v`` options
    show even more details.

``--without-provided``
    Build just the named packages without their provided dependencies. This is
    the default unless the ``--destination`` option is given too.


See also
--------

:ref:`bobpaths(7) <manpage-bobpaths>` :ref:`bob-status(1) <manpage-bob-status>`
:ref:`bob-init(1) <manpage-bob-init>`
