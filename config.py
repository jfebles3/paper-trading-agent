"""Settings from config.toml and Alpaca keys from .env."""
import os
import tomllib
from pathlib import Path

ROOT = Path(__file__).parent


def load(path=ROOT / "config.toml"):
    """Read config.toml and check the values, so a typo fails with a clear message instead of odd behavior."""
    with path.open("rb") as f:
        cfg = tomllib.load(f)
    try:
        limits = cfg["limits"]
        watchlist = limits["watchlist"]
        if not watchlist or not all(isinstance(s, str) and s.strip() for s in watchlist):
            raise ValueError('watchlist must be a non-empty list of tickers, like ["AAPL", "SPY"]')
        limits["watchlist"] = [s.strip().upper() for s in watchlist]
        for key in ("max_position_pct", "daily_loss_limit_pct"):
            if not isinstance(limits[key], (int, float)) or not 0 < limits[key] <= 1:
                raise ValueError(f"{key} must be between 0 and 1 (0.10 means 10%)")
        if not isinstance(limits["max_orders_per_run"], int) or limits["max_orders_per_run"] < 1:
            raise ValueError("max_orders_per_run must be a whole number of at least 1")
        model = cfg.setdefault("coach", {}).setdefault("model", "haiku")
        if not isinstance(model, str) or not model.strip():
            raise ValueError('coach model must be a model name, like "haiku" or "sonnet"')
        calls = cfg["coach"].setdefault("calls_per_hour", 30)
        if not isinstance(calls, int) or calls < 1:
            raise ValueError("coach calls_per_hour must be a whole number of at least 1")
    except KeyError as e:
        raise ValueError(f"{path.name} is missing {e}") from None
    except ValueError as e:
        raise ValueError(f"{path.name}: {e}") from None
    return cfg


def load_dotenv(path=ROOT / ".env"):
    if path.exists():
        for line in path.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                key, value = line.split("=", 1)
                os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


def save_env(values, path=ROOT / ".env"):
    """Set keys in .env (creating it if needed), keeping every other line, and in this process."""
    lines = path.read_text().splitlines() if path.exists() else []
    todo = dict(values)
    for i, line in enumerate(lines):
        key = line.split("=", 1)[0].strip()
        if "=" in line and not line.lstrip().startswith("#") and key in todo:
            lines[i] = f"{key}={todo.pop(key)}"
    lines += [f"{k}={v}" for k, v in todo.items()]
    path.write_text("\n".join(lines) + "\n")
    os.environ.update(values)
