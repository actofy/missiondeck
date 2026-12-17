"""One place that imports every module registering mission templates or job handlers, so each entry point sees the same set."""
import importlib
import logging
from collections.abc import Callable

from cc import config

MODULES = ("cc.reels", "cc.units", "cc.recipes", "cc.studio", "cc.product", "cc.scale", "cc.pages", "cc.cpp_publish", "cc.lanes", "cc.ads", "cc.sources", "cc.system", "cc.aeo", "cc.outreach", "cc.agent", "cc.decision_work", "cc.fetcher", "cc.aso_lane", "cc.store_push", "cc.release_checks", "cc.billing_followup", "cc.buttons", "cc.growth")
LOG = logging.getLogger("cc.registry")
FAILED: dict[str, str] = {}   # module -> the last import error (secrets removed); empty when everything loaded. The tick stores it in setting `registry.failed`.


def load(log: Callable[[str, str], None] | None = None) -> dict[str, str]:
    """Import each module on its own. A module that does not exist yet is skipped; any other error is logged with secrets removed
    (`log(stage, message)`, default the `cc.registry` logger) and does not stop the rest. A bad file (SyntaxError included) costs only its own
    templates and handlers. Returns the modules that failed, `{name: error}`; the same dict is `FAILED`."""
    FAILED.clear()
    for name in MODULES:
        try:
            importlib.import_module(name)
        except ModuleNotFoundError as e:
            if e.name != name:
                _report(log, name, e)
        except Exception as e:  # noqa: BLE001 - one broken module must not hide the others
            _report(log, name, e)
    return dict(FAILED)


def _report(log: Callable[[str, str], None] | None, name: str, e: Exception) -> None:
    message = f"{name}: {type(e).__name__}: {config.redact(str(e))}"
    FAILED[name] = message[:300]
    (log or (lambda stage, text: LOG.warning("[%s] %s", stage, text)))("handlers", message)
