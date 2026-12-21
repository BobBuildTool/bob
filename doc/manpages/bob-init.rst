.. _manpage-bob-init:

bob-init
========

.. only:: not man

   Name
   ----

   bob-init - Initialize out-of-source build tree

Synopsis
--------

::

    bob init [-h] PROJECT [BUILD]


Description
-----------

Setup a build directory that builds the project located at ``PROJECT``. By
default the current directory is initialized. Optionally the build directory
can be specified as 2nd parameter ``BUILD``. The directories to the build
directory will be created if they do not exist yet.

The ``PROJECT`` directory must contain a ``recipes`` directory. The recipes,
classes, plugins and all other files of the project are taken from there. The
build directory merely holds a ``.bob-project`` file that records the absolute
path of the project root directory. If the project is moved, the build
directory must be initialized again. A build directory can only be initialized
once. It is not necessary to initialize the project root directory itself.

All other Bob commands are then invoked in the build directory. They create
their workspaces in the build directory, leaving the project directory
untouched. This makes it possible to have any number of build directories for
the same project, e.g. with different configurations. The build directory can
hold its own ``default.yaml`` user configuration that is used in addition to
the one of the project. Likewise, a ``config.yaml`` file in the build directory
may hold additional layer settings (e.g. ``layersScmOverrides``) for managed
layers. See :ref:`configuration-config-layers` for details.

Example::

    $ bob init ~/src/myproject /tmp/build
    $ cd /tmp/build
    $ bob dev myapp

Options
-------

``-h, --help``
    Show the help message and exit.

See also
--------

:ref:`bob-build(1) <manpage-build>` :ref:`bob-dev(1) <manpage-dev>`
