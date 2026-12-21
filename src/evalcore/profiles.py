"""Offline research profile contract. Catalog membership is not proof of account access."""

import re

from evalcore.adapters.registry import get_adapter, list_adapters

CLAUDE = ("low", "medium", "high", "xhigh", "max")
CODEX = ("none", "low", "medium", "high", "xhigh", "max")
GEMINI = ("default",)
EFFORTS = {"claude": CLAUDE, "codex": CODEX, "gemini": GEMINI}
MODELS = {
    "claude": {
        "claude-sonnet-5-5": CLAUDE,
        "claude-haiku-5-5": CLAUDE,
        "claude-opus-5-5": CLAUDE,
        "claude-sonnet-4-6": ("low", "medium", "high", "max"),
        "claude-opus-4-6": ("low", "medium", "high", "max"),
    },
    "codex": {
        "gpt-6.1-sol": CODEX[1:],
        "gpt-5.5": CODEX[:-1],
        "gpt-5.4": CODEX[:-1],
        "gpt-5.3-codex": ("low", "medium", "high", "xhigh"),
    },
    "gemini": {
        "gemini-4-carbon": GEMINI,
        "gemini-4-neon": GEMINI,
        "gemini-3.8-flash": GEMINI,
    },
}
FAMILIES = {"claude": ("claude-",), "codex": ("gpt-", "openai/"), "gemini": ("gemini-",)}


def catalog():
    return {
        name: {"models": MODELS.get(name, {}), "efforts": EFFORTS.get(name, ())}
        for name in list_adapters()
    }


def assess(provider, model, effort):
    get_adapter(provider)
    known = MODELS.get(provider, {}).get(model)
    levels = known or EFFORTS.get(provider, ())
    error = None
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/+-]{0,159}", model):
        error = "Geçersiz model kimliği."
    elif provider == "gemini" and not re.fullmatch(r"gemini-[a-z0-9][a-z0-9.-]*", model):
        error = "Gemini için gemini- ile başlayan açık bir model kimliği gir."
    elif (
        any(
            model.lower().startswith(prefix) and provider != name
            for name, prefix in FAMILIES.items()
        )
        and provider in FAMILIES
    ):
        error = "Model ile sağlayıcı uyuşmuyor."
    elif levels and effort not in levels:
        error = "Bu profil için efor seçenekleri " + ", ".join(levels) + "."
    return {"known": bool(known), "efforts": list(levels), "error": error}


def validate_profiles(plan):
    owners = {}
    for p in plan.profiles:
        error = assess(p.provider, p.id, p.effort)["error"]
        if error:
            raise ValueError(f"{p.provider} / {p.id} · {error}")
        if owners.setdefault(p.id, p.provider) != p.provider:
            raise ValueError(
                "Fiyat karışıklığını önlemek için farklı sağlayıcılarda ayrı model kimlikleri kullan."
            )
