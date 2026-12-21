.. _manpage-ls-recipes:

bob-ls-recipes
==============

.. only:: not man

   Name
   ----

   bob-ls-recipes - List all known recipes

Synopsis
--------

::

    bob ls-recipes [-h] [-D DEFINES] [-c CONFIGFILE]
                   [--sandbox | --slim-sandbox | --dev-sandbox | --strict-sandbox | --no-sandbox]
                   [--all | --used | --orphaned] [--sources]


Description
-----------

List known recipes. In contrast to the :ref:`manpage-bob-ls` command, which works
on packages, this command works on recipes.

By default, all found recipes are printed (``--all``). Because the recipe YAML
files can declare more than one recipe (see
:ref:`configuration-recipes-multipackage`), the number of listed recipes is
usually bigger than the number of YAML files. Add the ``--sources`` option to
see which file declared what recipe.

The recipes are printed one per line, sorted by name. The output is suitable
to be used by scripts.

Note that listing used or orphaned recipes very much depends on the project
configuration. Especially when using layers, there may be a large number of
unused recipes. The used recipes are determined by calculating all packages.
The result thus depends on the configuration files (``-c``), the environment
definitions (``-D``) and the sandbox mode, just like for the other commands.

Options
-------

``-h, --help``
    Show the help message and exit.

``--all``
    List all recipes (default).

.. include:: std-opt-cfg.rst

``--orphaned``
    List recipes that are unused, i.e. that are not used by any package.

.. include:: std-opt-sandbox.rst

``--sources``
    Print source YAML file names. This includes the recipe and all inherited
    classes. The recipe name and the file names are separated by TAB
    characters.

``--used``
    List all used recipes. These are recipes that are referenced directly or
    transitively by a root package.
