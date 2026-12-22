"""SecForge FinOps: agente de FinOps para AWS com remediação aprovada por humanos."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("secforge-finops")
except PackageNotFoundError:  # pragma: no cover - só fora de uma instalação
    __version__ = "0.0.0"

__all__ = ["__version__"]
