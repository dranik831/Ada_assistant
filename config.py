import os
from dotenv import load_dotenv
from settings_store import (BASE_DIR, CACHE_DIR, DATA_DIR, ENV_FILE, LOGS_DIR, MODULES_DIR,
                            PERSONALITY_FILE, PERSONA_LOCAL_FILE, as_text, refresh)

_disk = refresh()
load_dotenv(ENV_FILE)


def setting(name, default=None):
    if name in os.environ:
        return os.environ[name]
    if name in _disk['settings']:
        return as_text(_disk['settings'][name])
    return default


TG_API_ID = setting("TG_API_ID", "").strip()
TG_API_HASH = setting("TG_API_HASH", "").strip()
TG_PHONE = setting("TG_PHONE", "").strip()

# Telegram proxy. The default is SOCKS5; MTProto requires a 32-character secret.
TG_PROXY_ENABLED = setting("TG_PROXY_ENABLED", "false").lower() == "true"
TG_PROXY_TYPE = setting("TG_PROXY_TYPE", "mtproxy").strip().lower()
TG_PROXY_HOST = setting("TG_PROXY_HOST", "127.0.0.1").strip()
TG_PROXY_PORT = int(setting("TG_PROXY_PORT", "1080"))
TG_PROXY_SECRET = setting("TG_PROXY_SECRET", "").strip()

if TG_PROXY_ENABLED:
    if TG_PROXY_TYPE == "mtproxy":
        # MTProto is selected by Telethon's connection class, not by a
        # string protocol name inside the proxy tuple.
        TG_PROXY = (TG_PROXY_HOST, TG_PROXY_PORT, TG_PROXY_SECRET)
        TG_CONNECTION_MODE = "mtproxy"
    elif TG_PROXY_TYPE in {"socks5", "socks5h", "http"}:
        # Optional SOCKS/HTTP credentials are read from the same secret fields.
        TG_PROXY_USERNAME = setting("TG_PROXY_USERNAME", "").strip()
        TG_PROXY = (TG_PROXY_TYPE, TG_PROXY_HOST, TG_PROXY_PORT, True, TG_PROXY_USERNAME or None, TG_PROXY_SECRET or None)
        TG_CONNECTION_MODE = "proxy"
    else:
        raise ValueError("TG_PROXY_TYPE должен быть mtproxy, socks5, socks5h или http")
else:
    TG_PROXY = None
    TG_CONNECTION_MODE = "direct"
ADMIN_USERNAME = setting("ADMIN_USERNAME", "dranik83").replace("@", "").strip()
ADMIN_USER_ID = int(setting("ADMIN_USER_ID", "0"))

# Устаревшая переменная одного провайдера; если задана без LLM_PROVIDERS,
# цепочка строится из неё одной (см. LLM_PROVIDER_CHAIN ниже).
LLM_PROVIDER = setting("LLM_PROVIDER", "").strip().lower()
GEMINI_API_KEY = setting("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = setting("GEMINI_MODEL", "gemini-2.5-flash").strip()
GEMINI_BASE_URL = setting(
    "GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/"
).strip()
LLM_BASE_URL = setting("LLM_BASE_URL", "https://api.openai.com/v1").strip()
LLM_API_KEY = setting("LLM_API_KEY", "").strip()
LLM_MODEL = setting("LLM_MODEL", "gpt-4o-mini").strip()
ANTHROPIC_API_KEY = setting("ANTHROPIC_API_KEY", "").strip()
ANTHROPIC_MODEL = setting("ANTHROPIC_MODEL", "claude-sonnet-4-5").strip()
ANTHROPIC_BASE_URL = setting("ANTHROPIC_BASE_URL", "https://api.anthropic.com").strip()
LLM_TIMEOUT_SECONDS = max(1, min(120, int(setting("LLM_TIMEOUT_SECONDS", "2"))))
LLM_STARTUP_TIMEOUT_SECONDS = max(1, min(120, int(setting("LLM_STARTUP_TIMEOUT_SECONDS", "2"))))
LLM_MAX_STEPS = max(1, min(50, int(setting("LLM_MAX_STEPS", "10"))))
LLM_FALLBACK_MESSAGES = max(1, min(1000, int(setting("LLM_FALLBACK_MESSAGES", "20"))))

_KNOWN_LLM_PROVIDERS = {"gemini", "openai_compatible", "anthropic"}


def _provider_settings(kind: str) -> dict:
    """base_url/api_key/model конкретного типа провайдера."""
    if kind == "gemini":
        return {"kind": kind, "base_url": GEMINI_BASE_URL,
                # Backward compatibility: older installations stored the Gemini key in LLM_API_KEY.
                "api_key": GEMINI_API_KEY or LLM_API_KEY, "model": GEMINI_MODEL}
    if kind == "anthropic":
        return {"kind": kind, "base_url": ANTHROPIC_BASE_URL, "api_key": ANTHROPIC_API_KEY, "model": ANTHROPIC_MODEL}
    if kind == "openai_compatible":
        return {"kind": kind, "base_url": LLM_BASE_URL, "api_key": LLM_API_KEY, "model": LLM_MODEL}
    raise ValueError(f"Неизвестный тип провайдера LLM: {kind}")


def _build_provider_chain() -> list[dict]:
    raw = setting("LLM_PROVIDERS", "").strip()
    if not raw and LLM_PROVIDER:
        # Обратная совместимость: старые инсталляции задавали один LLM_PROVIDER и
        # получали автоматический fallback на Gemini — сохраняем это поведение.
        raw = LLM_PROVIDER if LLM_PROVIDER == "gemini" else f"{LLM_PROVIDER},gemini"
    if not raw:
        raw = "openai_compatible,gemini"
    kinds = [item.strip().lower() for item in raw.split(",") if item.strip()]
    unknown = [kind for kind in kinds if kind not in _KNOWN_LLM_PROVIDERS]
    if unknown:
        raise ValueError(
            f"LLM_PROVIDERS содержит неизвестные провайдеры: {', '.join(unknown)}. "
            f"Доступны: {', '.join(sorted(_KNOWN_LLM_PROVIDERS))}."
        )
    chain = [_provider_settings(kind) for kind in kinds]
    # Провайдер без ключа бесполезен в цепочке — пропускаем его молча.
    return [item for item in chain if item["api_key"]]


# Цепочка провайдеров в порядке приоритета: [{"kind", "base_url", "api_key", "model"}, ...]
LLM_PROVIDER_CHAIN = _build_provider_chain()

# Обратная совместимость: "активный" провайдер — первый в цепочке (используется
# модулями, которым не нужна отказоустойчивость, например vision).
_primary = LLM_PROVIDER_CHAIN[0] if LLM_PROVIDER_CHAIN else _provider_settings("openai_compatible")
ACTIVE_LLM_BASE_URL = _primary["base_url"]
ACTIVE_LLM_API_KEY = _primary["api_key"]
ACTIVE_LLM_MODEL = _primary["model"]
# LLM_PROVIDER как имя первого провайдера цепочки — для логов и диагностики.
LLM_PROVIDER = _primary["kind"]

AUTONOMY_ENABLED = setting("AUTONOMY_ENABLED", "true").lower() == "true"
GROUP_AUTONOMY_ENABLED = setting("GROUP_AUTONOMY_ENABLED", "true").lower() == "true"
GROUP_REPLY_PROBABILITY = max(0.0, min(1.0, float(setting("GROUP_REPLY_PROBABILITY", "0.08"))))
GROUP_REPLY_COOLDOWN_MINUTES = max(1, int(setting("GROUP_REPLY_COOLDOWN_MINUTES", "20")))
MESSAGE_DEBOUNCE_SECONDS = max(0.2, float(setting("MESSAGE_DEBOUNCE_SECONDS", "0.35")))
SECRETARY_ENABLED = setting("SECRETARY_ENABLED", "true").lower() == "true"
CALENDAR_FILE = BASE_DIR / setting("CALENDAR_FILE", "data/calendar.json")
SCHEDULE_FILE = BASE_DIR / setting("SCHEDULE_FILE", "data/schedule.json")
MAINTENANCE_NAME = setting("MAINTENANCE_NAME", "Ада | ТЕХ РАБОТЫ ОК ДА")
NORMAL_NAME = setting("NORMAL_NAME", "Ада")
AUTONOMY_CHECK_INTERVAL = int(setting("AUTONOMY_CHECK_INTERVAL", "300"))
AUTONOMY_SILENCE_MINUTES = int(setting("AUTONOMY_SILENCE_MINUTES", "45"))
QUIET_HOURS_START = int(setting("QUIET_HOURS_START", "23"))
QUIET_HOURS_END = int(setting("QUIET_HOURS_END", "8"))

# Учебный портал УКРТБ (study.ukrtb.ru): расписание занятий.
UKRTB_GROUP_ID = setting("UKRTB_GROUP_ID", "bf399ce2-089f-11f1-9b37-864d651ef868").strip()
EMAIL_IMAP_HOST = setting("EMAIL_IMAP_HOST", "imap.gmail.com").strip()
EMAIL_USER = setting("EMAIL_USER", "").strip()
EMAIL_PASSWORD = setting("EMAIL_PASSWORD", "").strip()
UKRTB_GROUP_LABEL = setting("UKRTB_GROUP_LABEL", "ССА-17-26П").strip()

# Белый список системных команд (через запятую). Пусто = разрешены любые
# команды для Создателя; заполнено = только перечисленные программы.
SYSTEM_COMMAND_ALLOWLIST = [
    token.strip().lower()
    for token in setting("SYSTEM_COMMAND_ALLOWLIST", "").split(",")
    if token.strip()
]

# Контекст диалога: сколько последних чатов (включая текущий) и сколько
# последних сообщений из каждого передаётся модели. Фоновый чат (не текущий),
# который молчал дольше CONTEXT_FORGET_MINUTES, в контекст не попадает.
CONTEXT_CHATS = max(1, int(setting("CONTEXT_CHATS", "3")))
CONTEXT_MESSAGES_PER_CHAT = max(1, int(setting("CONTEXT_MESSAGES_PER_CHAT", "10")))
CONTEXT_FORGET_MINUTES = max(1, int(setting("CONTEXT_FORGET_MINUTES", "20")))

# Распознавание речи
VOICE_ENABLED = setting("VOICE_ENABLED", "true").lower() == "true"
# Пустой VISION_BASE_URL (по умолчанию) — модуль vision использует основной
# LLM-провайдер (ACTIVE_LLM_*) вместо отдельной vision-модели.
VISION_BASE_URL = setting("VISION_BASE_URL", "").strip()
VISION_MODEL = setting("VISION_MODEL", "").strip()
VISION_API_KEY = setting("VISION_API_KEY", "").strip()
VISION_TIMEOUT_SECONDS = max(5, int(setting("VISION_TIMEOUT_SECONDS", "120")))
BROWSER_HEADLESS = setting("BROWSER_HEADLESS", "true").strip().lower() not in {"false", "0", "no", "off"}
WHISPER_MODE = setting("WHISPER_MODE", "local").strip().lower()
WHISPER_API_URL = setting("WHISPER_API_URL", "").strip()
WHISPER_API_KEY = setting("WHISPER_API_KEY", "").strip()

DB_PATH = DATA_DIR / "ada.db"
SESSION_PATH = DATA_DIR / "ada_userbot"
