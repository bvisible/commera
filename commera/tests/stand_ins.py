# //// Neoffice — added file (no upstream equivalent)
import sys
from contextlib import contextmanager


@contextmanager
def stand_in(modules: dict):
	"""`modules` until the end of the block; None for one the site has not. `patch.dict(sys.modules)` also forgets every
	module first imported meanwhile: imported again by a later test, its classes are not the same any more."""
	missing = object()
	before = {name: sys.modules.get(name, missing) for name in modules}
	sys.modules.update(modules)
	try:
		yield
	finally:
		for name, module in before.items():
			if module is missing:
				sys.modules.pop(name, None)
			else:
				sys.modules[name] = module
