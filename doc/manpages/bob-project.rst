.. _manpage-bob-project:

bob-project
===========

.. only:: not man

   Name
   ----

   bob-project - Create IDE project files

Synopsis
--------

::

    bob project [-h] [--list] [-D DEFINES] [-c CONFIGFILE] [-e NAME] [-E]
                [--download MODE] [--resume] [-n] [-b] [-j [JOBS]]
                [--sandbox | --slim-sandbox | --dev-sandbox | --strict-sandbox | --no-sandbox]
                [projectGenerator] [package] ...


Description
-----------

Generate project files for an IDE. The project files make the sources of a
package and all its dependencies accessible in the IDE. Building the package
from the IDE invokes :ref:`bob dev <manpage-dev>` with the same options that
were used to generate the project.

The ``projectGenerator`` argument selects the IDE. The following generators
are built into Bob:

* ``eclipseCdt``: Eclipse CDT
* ``qt-creator``: QtCreator
* ``vscode``: Visual Studio Code
* ``vs2019``: Visual Studio 2019 (only available on Windows)

Plugins may provide further generators (see :ref:`extending-generators`). Use
``--list`` to show all available generators.

The ``package`` argument is the path of the package for which the project is
generated. It must be a plain path of package names separated by ``/``, e.g.
``foo/bar``. Wildcards, predicates and the other features of the query language
are not supported, but aliases are substituted. See :ref:`bobpaths(7)
<manpage-bobpaths>` for details. All arguments after the package are passed to
the generator. See the following sections for the
options of the built-in generators.

Before the project files are generated, the package is built by :ref:`bob dev
<manpage-dev>`. This makes sure that all sources are checked out and lets the
generator find the executables of the package. The build options ``-D``,
``-c``, ``-e``, ``-E``, ``--download``, ``-j`` and the sandbox mode are passed
to *bob dev*. They are also used whenever the project is built from the IDE.
By default, the project files are put into the ``projects/<name>`` directory,
where ``<name>`` is the name of the package.

Options
-------

The following options must be given before the ``projectGenerator`` argument.

``-h, --help``
    Show the help message and exit.

``-b``
    Only build (bob dev -b) before generating project files. No checkout.

    Existing sources are not updated. See the ``--build-only`` option of
    :ref:`bob dev <manpage-dev>` for details.

.. include:: std-opt-cfg.rst

``--dev-sandbox``
    Enable development sandboxing.

    Always build packages in an isolated environment where only declared
    dependencies are visible. If a sandbox image is available, it is used.
    Otherwise the host paths are made read-only.

``--download MODE``
    Download from binary archive (yes, no, deps, packages=<regex>). Defaults to
    ``no``.

    See :ref:`bob-dev(1) <manpage-dev>` for details.

``-e NAME``
    Preserve environment variable. May be given more than once. See
    :ref:`bob-dev(1) <manpage-dev>` for details.

``-E``
    Preserve whole environment. See :ref:`bob-dev(1) <manpage-dev>` for
    details.

``-j, --jobs [JOBS]``
    Specifies the number of jobs to run simultaneously. If given without an
    argument, as many jobs as there are processors on the machine are run. See
    :ref:`bob-dev(1) <manpage-dev>` for details.

``--list``
    List available generators and exit.

``-n``
    Do not build (bob dev) before generating project files. Run targets may not
    work.

    Without the build, the sources of the packages might be missing and the
    executables of the package cannot be found. The project may thus be
    incomplete.

``--no-sandbox``
    Disable sandboxing. This is the default.

``--resume``
    Resume build where it was previously interrupted. See
    :ref:`bob-dev(1) <manpage-dev>` for details.

``--sandbox``
    Enable partial sandboxing.

    Build packages in an ephemeral container if a sandbox image is available
    for the package. Inside the sandbox, stable execution paths are used. In
    absence of a sandbox image, no isolation is performed.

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

Eclipse CDT project generator
-----------------------------

::

    bob project eclipseCdt <package> [-h] [-u] [--buildCfg BUILDCFG] [--overwrite]
                            [--destination DEST] [--name NAME]
                            [--exclude EXCLUDES] [-I ADDITIONAL_INCLUDES]

The Eclipse CDT generator has the following specific options. They have to be
passed on the command line *after* the package name.

``--buildCfg BUILDCFG``
    Add a new build configuration. Format: <Name>::<flags>. Flags are passed
    to bob dev. See bob dev for a list of available flags.

``--destination DEST``
    Destination of project files. Defaults to ``projects/NAME``.

``--exclude EXCLUDES``
    Packages will be marked as 'exclude from build' in eclipse. Useful if
    indexer runs OOM.

``-I ADDITIONAL_INCLUDES``
    Additional include directories. They are added recursively, starting from
    the given directory.

``--name NAME``
    Name of project. Defaults to the name of the package.

``--overwrite``
    Remove destination folder before generating.

``-u, --update``
    Update project files (.project).


QtCreator project generator
---------------------------

::

    bob project qt-creator <package> [-h] [-u] [--buildCfg BUILDCFG] [--overwrite]
                           [--destination DEST] [--name NAME]
                           [-I ADDITIONAL_INCLUDES] [-f Filter]
                           [--exclude Excludes] [--include Includes] [--kit KIT]
                           [-S START_INCLUDES] [-C CONFIG_DEF]

This generator also supports generation of project files for native Windows QtCreator 
by using MSYS2. The prerequisite is, that MSYS2 must be started by msys2_shell.cmd script.

The QtCreator project generator has the following specific options. They have
to be passed on the command line *after* the package name.

``--buildCfg BUILDCFG``
    Add a new build configuration. Format: <Name>::<flags>. Flags are passed
    to bob dev.

``--destination DEST``
    Destination of project files. Defaults to ``projects/NAME``.

``-f Filter, --filter Filter``
    File filter. A regex for matching additional files.

``--exclude Excludes``
    Package filter. A regex for excluding packages in QTCreator.

``--include Includes``
    Include package filter. A regex for including only the specified packages in QTCreator.
    Use single quotes to specify your regex. For example: --include 'foobar-.*'
    You can also mix the Includes with the Excludes. In this case always use the Includes option beforehand.
    For example: --include 'foobar-.*' --exclude 'foobar-baz' This will ensure you only include packages
    with foobar-* but excludes the foobar-baz package.

``-I ADDITIONAL_INCLUDES``
    Additional include directories. They are added recursively, starting from
    the given directory.

``--kit KIT``
    Name of the kit to use for this project.

    Qt Creator usually auto-detects your installed compilers on the system and
    creates one or more "kits" based on the detected settings. Bob will use the
    "Desktop" kit by default. The generator cannot create a project if
    QtCreator is not installed. If the "Desktop" kit is missing you have to
    create one or specify an existing one with the ``--kit`` option.

    See the online documentation [#l1]_ for more information.

``--name NAME``
    Name of project. Defaults to the name of the package.

``--overwrite``
    Remove destination folder before generating.

``-u, --update``
    Update project files (.files, .includes, .config)

``-S START_INCLUDES``
    Additional include directories, will be placed at the beginning of the include list.

``-C CONFIG_DEF``
    Add line to .config file. Can be used to specify preprocessor defines used by the QTCreator.


.. _manpage-project-vscode:

Visual Studio Code project generator
------------------------------------

::

    bob project vscode <package> [-h] [--name NAME] [--destination DEST]
                       [--overwrite] [-u] [--exclude EXCLUDES]
                       [--include INCLUDE] [-I ADDITIONAL_INCLUDES]
                       [-S START_INCLUDES] [-f Filter] [--sort]

The Visual Studio Code generator will generate a single .code-workspace file which could be opened in the Visual Studio Code. 

The Visual Studio Code generator has the following specific options. They have to be
passed on the command line *after* the package name.

``--name NAME``
    Name of project. Defaults to the name of the package.

``--destination DEST``
    Destination of project files. Defaults to ``projects/NAME``.

``--overwrite``
    Remove destination folder before generating.

``-u, --update``
    Update project files. This option is accepted for compatibility with the
    other generators. The Visual Studio Code generator always writes the
    complete workspace file.

``--exclude EXCLUDES``
    Package filter. A regex for excluding packages in VSCode.

``--include INCLUDE``
    Include package filter. A regex for including only the specified packages in VSCode.
    Use single quotes to specify your regex. For example: --include 'foobar-.*'
    You can also mix the Includes with the Excludes. In this case always use the Includes option beforehand.
    For example: --include 'foobar-.*' --exclude 'foobar-baz' This will ensure you only include packages
    with foobar-* but excludes the foobar-baz package.

``-I ADDITIONAL_INCLUDES``
    Additional include directories. They are added recursively, starting from
    the given directory.

``-S START_INCLUDES``
    Additional include directories, will be placed at the beginning of the include list.

``-f Filter, --filter Filter``
    File filter. A regex for matching additional files.

``--sort``
    Sort the dependent packages by name (default: unsorted)

Visual Studio 2019 project generator
------------------------------------

::

    bob project vs2019 <package> [-h] [--name NAME] [--destination DEST]
                       [--overwrite] [-u] [--exclude EXCLUDES]
                       [--include INCLUDE] [-I ADDITIONAL_INCLUDES]
                       [-S START_INCLUDES] [-f Filter] [--uuid UUID]

The Visual Studio 2019 generator creates a solution (``.sln``) with one
project for each package. It is only available on Windows. If Bob is run in
MSYS2, it must be started by the ``msys2_shell.cmd`` script.

The generator supports the same options as the Visual Studio Code generator,
except ``--sort``. With ``-u``, the build script and the user settings of the
projects (``.vcxproj.user``) are not overwritten. Additionally, the following
option is available:

``--uuid UUID``
    Set the UUID of the solution. By default, a random UUID is generated. The
    UUIDs of the projects are derived from it.


External links
--------------

.. [#l1] https://doc.qt.io/qtcreator/creator-configuring.html#checking-build-and-run-settings
