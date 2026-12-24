"""Configuration lue dans les variables d'environnement."""
import os
from dataclasses import dataclass, field


def _bool(name: str, default: bool = False) -> bool:
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class Faults:
    """Interrupteurs de panne. Modifiables à chaud via /admin/faults."""

    error_rate: float = 0.0        # 0.3 = 30 % des requêtes en erreur 500
    latency_ms: int = 0            # délai ajouté à chaque requête
    memory_leak: bool = False      # consomme de la mémoire sans la libérer
    memory_leak_mb_per_s: int = 10 # vitesse de la fuite

    @classmethod
    def from_env(cls) -> "Faults":
        return cls(
            error_rate=float(os.getenv("FAULT_ERROR_RATE", "0")),
            latency_ms=int(os.getenv("FAULT_LATENCY_MS", "0")),
            memory_leak=_bool("FAULT_MEMORY_LEAK"),
            memory_leak_mb_per_s=int(os.getenv("FAULT_MEMORY_LEAK_MB_PER_S", "10")),
        )

    def validate(self) -> None:
        if not 0.0 <= self.error_rate <= 1.0:
            raise ValueError("error_rate doit être entre 0 et 1")
        if self.latency_ms < 0 or self.memory_leak_mb_per_s < 0:
            raise ValueError("latency_ms et memory_leak_mb_per_s doivent être positifs")


@dataclass
class Settings:
    service_name: str = field(default_factory=lambda: os.getenv("SERVICE_NAME", "unknown"))
    service_version: str = field(default_factory=lambda: os.getenv("SERVICE_VERSION", "dev"))
    log_level: str = field(default_factory=lambda: os.getenv("LOG_LEVEL", "INFO"))
    # Jeton de la route /admin/faults. Vide = route désactivée.
    admin_token: str = field(default_factory=lambda: os.getenv("ADMIN_TOKEN", ""))
    faults: Faults = field(default_factory=Faults.from_env)
