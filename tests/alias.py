"""The old tools' names for their tests: ``shellcentral.core`` is answered with that module's place in NikShBridge.

The tests stay as they are in the old tool, so their changes can be taken over like any other file (docs/UPSTREAM.md). Each old tool has a
folder here laid out like its repository, with a package of its name that calls :func:`install`. A process that a test starts finds that
package first, too, and never an installed old tool.
"""

import importlib
import importlib.abc
import importlib.util
import os
import sys
import types


def install(top, place, spec, homes):
    """*place(dotted name)* says where a module is; *homes*: the old tool's environment variables and ours."""
    packages = (top, top + ".gui")
    for old, new in homes.items():
        if old in os.environ:
            os.environ[new] = os.environ[old]
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if repo not in sys.path:
        sys.path.append(repo)

    class Package(types.ModuleType):
        """The package itself and its ``gui``: what is read or patched there is read or patched at its place."""

        def __init__(self, name):
            super().__init__(name)
            self.__dict__.update(__path__=[], _real=importlib.import_module(place(name)))

        def __getattr__(self, name):
            if name == "__version__":
                return importlib.import_module("nikshbridge").__version__
            if name.startswith("__"):
                return getattr(self._real, name)
            value = getattr(self._real, name, None)
            if value is None or isinstance(value, types.ModuleType):
                try:
                    return importlib.import_module(f"{self.__name__}.{name}")
                except ModuleNotFoundError:
                    if not hasattr(self._real, name):
                        raise AttributeError(name) from None
            return value

        def __setattr__(self, name, value):
            if name == "__version__":
                importlib.import_module("nikshbridge").__version__ = value
            elif name.startswith("__") or isinstance(value, types.ModuleType):
                self.__dict__[name] = value
            else:
                setattr(self._real, name, value)

        def __delattr__(self, name):
            delattr(self._real, name)

    class Alias(importlib.abc.MetaPathFinder, importlib.abc.Loader):
        def find_spec(self, name, path=None, target=None):
            if not name.startswith(top + "."):
                return None
            if name.endswith(".__main__"):
                real = importlib.util.find_spec(place(name))
                return importlib.util.spec_from_file_location(name, real.origin) if real else None
            if importlib.util.find_spec(place(name)) is None:
                return None
            return importlib.util.spec_from_loader(name, self, is_package=name in packages)

        def create_module(self, spec):
            if spec.name in packages:
                return Package(spec.name)
            module = importlib.import_module(place(spec.name))
            module.__dict__["_own_spec"] = module.__spec__
            return module

        def exec_module(self, module):
            if not isinstance(module, Package):
                module.__spec__ = module.__dict__.pop("_own_spec")

    sys.meta_path.insert(0, Alias())
    package = Package(top)
    package.__dict__["__spec__"] = spec
    sys.modules[top] = package
